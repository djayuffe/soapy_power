"""Session lifecycle, transport integrity and web wiring. Never opens an SDR."""

import io
import json
import os
from pathlib import Path
from unittest import mock
import plistlib
import threading
import time
import urllib.request
import urllib.error
import zipfile

import pytest
from soapypower import gui
from soapypower.gui_service import atomic_json
from soapypower.session_store import zip_path

NAME = 'fullrange-20261202-120000'


@pytest.fixture
def workspace(tmp_path):
    c = gui.Control(Path(__file__).resolve().parents[1], tmp_path, queue=lambda args: 'test-job')
    folder = tmp_path / NAME
    folder.mkdir()
    atomic_json(folder / 'captures.json', dict(status='completed', captures=[]))
    (folder / 'features-on.jsonl').write_text(
        json.dumps(
            dict(
                power=[-80, -81, -82],
                estimated_bins=[1],
                masked_bins=[2],
                first_bin_center_hz=100e6,
                step_hz=100,
                time_stop='2026-12-02T12:00:01+00:00',
                metadata={},
            )
        )
        + '\n',
        encoding='utf-8',
    )
    (folder / 'analysis').mkdir()
    (folder / 'analysis/index.html').write_text('<h1>Saved</h1>', encoding='utf-8')
    return c, folder


def wait(c, answer):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        result = next((j for j in c.store.snapshot()['jobs'] if j['id'] == answer['maintenance_id']), None)
        if result and result['state'] not in ('running', 'queued'):
            return result
        time.sleep(0.01)
    raise AssertionError('Maintenance timed out')


def operation(c, action, name=NAME):
    return wait(c, c.store.action(dict(action=action, session=name)))


def empty_trash(c):
    return wait(c, c.store.action(dict(action='empty-trash')))


def test_metadata_archive_trash_restore_preserve_capture(workspace):
    c, folder = workspace
    before = (folder / 'features-on.jsonl').read_bytes()
    c.store.save(dict(session=NAME, label='Øresund receiver', notes='Saved antenna setup'))
    assert c.catalog()[0]['label'] == 'Øresund receiver'
    assert operation(c, 'archive')['state'] == 'completed'
    assert c.catalog()[0]['archived']
    assert operation(c, 'unarchive')['state'] == 'completed'
    assert not c.catalog()[0]['archived']
    deleted = operation(c, 'delete')
    assert deleted['state'] == 'completed' and not folder.exists()
    assert c.catalog() == []
    assert c.store.snapshot()['trash'][0]['session'] == NAME
    restored = operation(c, 'restore', deleted['id'])
    assert restored['state'] == 'completed' and restored['restored_session'] == NAME, restored
    assert (folder / 'features-on.jsonl').read_bytes() == before
    assert c.store.snapshot()['trash'] == []


def test_package_roundtrip_verifies_all_files_and_refuses_overwrite(workspace):
    c, folder = workspace
    before = (folder / 'features-on.jsonl').read_bytes()
    packed = operation(c, 'pack')
    assert packed['state'] == 'completed'
    source = c.store.package(packed['id']).read_bytes()
    collided = wait(c, c.store.upload(io.BytesIO(source), len(source)))
    assert collided['state'] == 'failed' and 'exists' in collided['error']
    assert (folder / 'features-on.jsonl').read_bytes() == before
    operation(c, 'delete')
    loaded = wait(c, c.store.upload(io.BytesIO(source), len(source)))
    assert loaded['state'] == 'completed'
    assert (folder / 'features-on.jsonl').read_bytes() == before
    assert c.detail(NAME)['live']['power'] == [-80, None, None]
    assert c.detail(NAME)['visuals'][0]['url'].endswith('/analysis/index.html')


def test_package_rejects_external_link_without_publishing(workspace, tmp_path):
    c, folder = workspace
    outside = tmp_path / 'private.txt'
    outside.write_text('private', encoding='utf-8')
    try:
        (folder / 'outside').symlink_to(outside)
    except OSError:
        pytest.skip('Symlink privilege unavailable')
    packed = operation(c, 'pack')
    assert packed['state'] == 'failed' and 'external link' in packed['error']
    assert not list(c.store.packages.glob('*.zip')) and not list(c.store.packages.glob('*.partial'))


@pytest.mark.parametrize('action', ['archive', 'delete', 'pack'])
def test_active_session_cannot_be_moved_or_packed(workspace, action):
    c, folder = workspace
    atomic_json(folder / 'captures.json', dict(status='running'))
    answer = operation(c, action)
    assert answer['state'] == 'failed' and folder.exists()


def test_report_lease_blocks_mutation(workspace):
    c, folder = workspace
    from soapypower.gui_service import file_lock

    with file_lock(folder / '.report.lock'):
        answer = operation(c, 'delete')
    assert answer['state'] == 'failed' and folder.exists()


def test_only_one_operation_and_enqueue_rejects_during_maintenance(workspace):
    c, folder = workspace
    started = threading.Event()
    release = threading.Event()

    def worker(dest, update):
        started.set()
        release.wait(3)

    answer = c.store.start('test', NAME, worker)
    assert started.wait(2)
    try:
        with pytest.raises(RuntimeError):
            c.store.action(dict(action='delete', session=NAME))
        with pytest.raises(RuntimeError):
            c.enqueue(['probe'])
        with pytest.raises(RuntimeError):
            c.store.save(dict(session=NAME, label='new'))
    finally:
        release.set()
    assert wait(c, answer)['state'] == 'completed'


@pytest.mark.parametrize('path', ['../x', '/x', 'C:/x', r'..\x', 'session//file', 'session/./file', None])
def test_zip_paths_are_portable_and_contained(path):
    with pytest.raises(ValueError):
        zip_path(path)


def test_checksum_corruption_never_publishes_session(workspace):
    c, folder = workspace
    packed = operation(c, 'pack')
    source = io.BytesIO(c.store.package(packed['id']).read_bytes())
    bad = io.BytesIO()
    with zipfile.ZipFile(source) as original, zipfile.ZipFile(bad, 'w') as changed:
        for name in original.namelist():
            data = original.read(name)
            if name == 'session/features-on.jsonl':
                data = b'x' * len(data)
            changed.writestr(name, data)
    operation(c, 'delete')
    raw = bad.getvalue()
    result = wait(c, c.store.upload(io.BytesIO(raw), len(raw)))
    assert result['state'] == 'failed' and 'checksum' in result['error'] and not folder.exists()


def test_truncated_upload_releases_admission(workspace):
    c, _ = workspace
    with pytest.raises(ValueError, match='Incomplete'):
        c.store.upload(io.BytesIO(b'x'), 10)
    assert not c.store.active()
    assert operation(c, 'archive')['state'] == 'completed'


def test_large_queue_is_not_alphabetically_truncated(workspace):
    c, _ = workspace
    q = c.sessions / 'queue'
    q.mkdir()
    for i in range(205):
        (q / f'a-{i:03}.json').write_bytes(plistlib.dumps(dict(mode='scan', not_before=int(time.time()) + 86400)))
    (q / 'z-next.json').write_bytes(plistlib.dumps(dict(mode='scan', queued_utc=1)))
    assert len(c.pending()) == 206 and c.pending()[0]['id'] == 'z-next'


def test_atlas_rejects_reversed_time_and_handles_bad_summary(workspace):
    c, folder = workspace
    out = folder / 'analysis/synthesis'
    out.mkdir()
    atomic_json(out / 'atlas.json', dict(t0=10, t1=9, bands=[]))
    assert not json.loads(c.atlas(NAME))['available']
    atomic_json(out / 'atlas.json', dict(t0=10, t1=20, bands=[]))
    atomic_json(out / 'synthesis.json', dict(sky=['broken'], link=['broken']))
    assert json.loads(c.atlas(NAME))['available']


def test_restoration_does_not_replace_existing_session(workspace):
    c, folder = workspace
    deleted = operation(c, 'delete')
    folder.mkdir()
    (folder / 'new.txt').write_text('new', encoding='utf-8')
    restored = operation(c, 'restore', deleted['id'])
    assert restored['state'] == 'failed' and (folder / 'new.txt').read_text(encoding='utf-8') == 'new'
    assert len(c.store.snapshot()['trash']) == 1


def test_empty_trash_requires_action_only_and_removes_all_entries(workspace):
    c, folder = workspace
    second = folder.with_name('fullrange-20261202-120001')
    second.mkdir()
    atomic_json(second / 'captures.json', dict(status='completed', captures=[]))
    (second / 'raw.jsonl').write_text('{}\n', encoding='utf-8')
    operation(c, 'delete')
    operation(c, 'delete', second.name)
    assert len(c.store.snapshot()['trash']) == 2
    with pytest.raises(ValueError, match='empty-trash'):
        c.store.action(dict(action='empty-trash', session=NAME))
    with pytest.raises(ValueError, match='empty-trash'):
        c.store.action(dict(action='empty-trash', extra=True))
    result = empty_trash(c)
    assert result['state'] == 'completed'
    assert result['removed_trash_entries'] == 2 and result['removed_sessions'] == 2
    assert c.store.snapshot()['trash'] == []
    assert not folder.exists() and not second.exists()
    assert list(c.store.trash.iterdir()) == []
    again = empty_trash(c)
    assert again['state'] == 'completed'
    assert again['removed_trash_entries'] == 0 and again['removed_sessions'] == 0


def test_purge_removes_only_the_chosen_trash_entry(workspace):
    c, folder = workspace
    second = folder.with_name('fullrange-20261202-120001')
    second.mkdir()
    atomic_json(second / 'captures.json', dict(status='completed', captures=[]))
    operation(c, 'delete')
    operation(c, 'delete', second.name)
    first, other = sorted(c.store.snapshot()['trash'], key=lambda e: e['session'] != NAME)
    with pytest.raises(ValueError, match='Invalid trash entry'):
        c.store.action(dict(action='purge', session='../' + first['id']))
    assert operation(c, 'purge', 'f' * 32)['state'] == 'failed'
    result = operation(c, 'purge', first['id'])
    assert result['state'] == 'completed' and result['removed_trash_entries'] == 1 and result['removed_sessions'] == 1
    assert [e['id'] for e in c.store.snapshot()['trash']] == [other['id']]
    assert (c.store.trash / other['id'] / 'session').is_dir() and not (c.store.trash / first['id']).exists()


def test_delete_package_removes_only_the_zip(workspace):
    c, folder = workspace
    done = operation(c, 'pack')
    assert done['state'] == 'completed'
    zipped = c.store.packages / (done['id'] + '.zip')
    assert zipped.is_file()
    assert next(j for j in c.store.snapshot()['jobs'] if j['id'] == done['id'])['package_available'] is True
    with pytest.raises(ValueError, match='Invalid package id'):
        c.store.action(dict(action='delete-package', session='../x'))
    result = operation(c, 'delete-package', done['id'])
    assert result['state'] == 'completed' and result['freed_bytes'] > 0
    assert not zipped.exists() and folder.is_dir()
    assert next(j for j in c.store.snapshot()['jobs'] if j['id'] == done['id'])['package_available'] is False
    assert operation(c, 'delete-package', done['id'])['state'] == 'failed'


def test_destructive_operations_are_audited(workspace):
    c, folder = workspace
    operation(c, 'archive')
    operation(c, 'delete')
    entry = c.store.snapshot()['trash'][0]
    operation(c, 'purge', entry['id'])
    empty_trash(c)
    lines = [json.loads(x) for x in (c.store.root / '.session-audit.jsonl').read_text(encoding='utf-8').splitlines()]
    assert [x['action'] for x in lines] == ['delete', 'purge', 'empty-trash']
    assert all(x['state'] == 'completed' and x['utc'].endswith('Z') for x in lines)
    assert lines[1]['removed_sessions'] == 1 and str(folder) not in json.dumps(lines)


def test_delete_packages_removes_every_zip_and_needs_action_only(workspace):
    c, folder = workspace
    first, second = operation(c, 'pack'), operation(c, 'pack')
    stray = c.store.packages / 'notes.txt'
    stray.write_text('keep', encoding='utf-8')
    with pytest.raises(ValueError, match='delete-packages'):
        c.store.action(dict(action='delete-packages', session=NAME))
    result = wait(c, c.store.action(dict(action='delete-packages')))
    assert result['state'] == 'completed' and result['removed_packages'] == 2 and result['freed_bytes'] > 0
    assert not list(c.store.packages.glob('*.zip')) and stray.exists() and folder.is_dir()
    assert all(j['package_available'] is False for j in c.store.snapshot()['jobs'] if j['id'] in (first['id'], second['id']))
    assert wait(c, c.store.action(dict(action='delete-packages')))['removed_packages'] == 0


def test_trash_entry_records_its_size(workspace):
    c, folder = workspace
    expected = sum(p.stat().st_size for p in folder.rglob('*') if p.is_file())
    operation(c, 'delete')
    assert c.store.snapshot()['trash'][0]['bytes'] == expected > 0


def test_sweep_frees_interrupted_operation_leftovers_but_not_live_staging(workspace):
    c, folder = workspace
    store = c.store
    dead = store.jobs / ('a' * 32)
    (dead / 'session').mkdir(parents=True)
    (dead / 'session' / 'big.bin').write_bytes(b'x' * 4096)
    (dead / 'upload.zip').write_bytes(b'y' * 1024)
    atomic_json(dead / 'job.json', dict(id='a' * 32, action='import', state='running'))
    finished = store.jobs / ('b' * 32)
    finished.mkdir()
    (finished / 'upload.zip').write_bytes(b'keep')
    atomic_json(finished / 'job.json', dict(id='b' * 32, action='import', state='completed'))
    fresh = store.jobs / ('c' * 32)  # upload staging of an import that has not written its record yet
    fresh.mkdir()
    (fresh / 'upload.zip').write_bytes(b'live')
    old = store.jobs / ('d' * 32)
    old.mkdir()
    (old / 'upload.zip').write_bytes(b'abandoned')
    os.utime(old, (1, 1))
    store.packages.mkdir(exist_ok=True)
    (store.packages / ('e' * 32 + '.partial')).write_bytes(b'z' * 512)
    orphan = store.trash / ('f' * 32)
    orphan.mkdir(parents=True)
    atomic_json(orphan / 'entry.json', dict(id='f' * 32, session=NAME))
    assert store.sweep() == 4096 + 1024 + 9 + 512
    assert not (dead / 'session').exists() and not (dead / 'upload.zip').exists() and (dead / 'job.json').is_file()
    assert (finished / 'upload.zip').read_bytes() == b'keep' and (fresh / 'upload.zip').read_bytes() == b'live'
    assert not old.exists() and not list(store.packages.glob('*.partial')) and not orphan.exists()
    audit = [json.loads(x) for x in (store.root / '.session-audit.jsonl').read_text(encoding='utf-8').splitlines()]
    assert audit[-1]['action'] == 'sweep' and audit[-1]['freed_bytes'] == 4096 + 1024 + 9 + 512
    assert store.sweep() == 0


def test_sweep_is_skipped_while_another_process_holds_the_store_lease(workspace):
    from soapypower.gui_service import file_lock

    c, folder = workspace
    dead = c.store.jobs / ('a' * 32)
    dead.mkdir(parents=True)
    (dead / 'upload.zip').write_bytes(b'y')
    atomic_json(dead / 'job.json', dict(id='a' * 32, action='import', state='running'))
    with file_lock(c.store.root / '.session-store.lock', blocking=False):
        assert c.store.sweep() == 0
    assert (dead / 'upload.zip').exists()


def test_purge_and_empty_trash_remove_sessions_with_internal_generation_links(workspace):
    c, folder = workspace
    (folder / '.analysis-generations' / 'gen-1').mkdir(parents=True)
    (folder / '.analysis-generations' / 'gen-1' / 'result.json').write_text('{}', encoding='utf-8')
    try:
        (folder / 'latest-analysis').symlink_to('.analysis-generations/gen-1', target_is_directory=True)
        (folder / 'dangling').symlink_to('.gone-generations/none', target_is_directory=True)
    except OSError:
        pytest.skip('Symlink privilege unavailable')
    operation(c, 'delete')
    entry = c.store.snapshot()['trash'][0]
    result = operation(c, 'purge', entry['id'])
    assert result['state'] == 'completed' and result['removed_sessions'] == 1
    assert list(c.store.trash.iterdir()) == []


def test_empty_trash_rejects_links_without_deleting_entries(workspace, tmp_path):
    c, folder = workspace
    operation(c, 'delete')
    entry = next(c.store.trash.iterdir())
    outside = tmp_path / 'outside'
    outside.mkdir()
    (outside / 'keep.txt').write_text('keep', encoding='utf-8')
    try:
        (entry / 'session' / 'escape').symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip('Symlink privilege unavailable')
    failed = empty_trash(c)
    assert failed['state'] == 'failed' and 'links' in failed['error']
    assert entry.is_dir() and (entry / 'session' / 'features-on.jsonl').is_file()
    assert (outside / 'keep.txt').read_text(encoding='utf-8') == 'keep'
    (entry / 'session' / 'escape').unlink()
    top = c.store.trash / ('f' * 32)
    top.symlink_to(outside, target_is_directory=True)
    failed = empty_trash(c)
    assert failed['state'] == 'failed' and 'links' in failed['error']
    assert entry.is_dir() and top.is_symlink()
    assert (outside / 'keep.txt').read_text(encoding='utf-8') == 'keep'


@pytest.mark.skipif(os.name == 'nt', reason='POSIX-only: the native runner lease is a flock held by the macOS runner')
def test_empty_trash_waits_for_runner_lease(workspace):
    c, folder = workspace
    operation(c, 'delete')
    from soapypower.gui_service import file_lock

    native = gui.Control(c.repo, c.sessions)
    with file_lock(c.sessions / '.runner.lock'):
        with pytest.raises(RuntimeError):
            native.store.action(dict(action='empty-trash'))
    assert len(c.store.snapshot()['trash']) == 1
    result = empty_trash(native)
    assert result['state'] == 'completed' and result['removed_trash_entries'] == 1
    assert c.store.snapshot()['trash'] == []


def test_empty_trash_ui_confirmation_and_action_only_request(tmp_path):
    from test_gui_realtime import run_js

    html = (Path(__file__).resolve().parents[1] / 'soapypower/web/index.html').read_text(encoding='utf-8')
    assert 'id="session-trash-empty-button"' in html
    assert 'id="session-empty-trash-dialog"' in html and 'id="session-empty-trash-confirm"' in html
    run_js(
        tmp_path,
        r'''
const vm=require('vm'),fs=require('fs'),assert=require('assert');
const nodes=new Map();
function field(id){if(!nodes.has(id))nodes.set(id,{value:'',options:[],dataset:{},files:[],hidden:false,disabled:false,textContent:'',childNodes:[],className:'',
 replaceChildren(...args){this.childNodes=args;},append(){},setAttribute(){},showModal(){this.open=true;},close(){this.open=false;},click(){},addEventListener(){}});return nodes.get(id);}
const requests=[];
const context={console,$:field,model:{state:{sessions:[],storage:{jobs:[],trash:[{id:'a'.repeat(32),session:'fullrange-test',label:'Old'}]},busy:false},selected:null},
 put:(id,value)=>field(id).textContent=value,document:{createDocumentFragment:()=>({append(){}}),createElement:()=>({className:'',append(){},setAttribute(){}})},
 fresh:()=>true,active:()=>false,notify(){},refresh(){},renderSessions(){},selectSession(){},
 request:async(path,body)=>{requests.push([path,body]);return {maintenance_id:'b'.repeat(32)};},
 localStorage:{setItem(){},getItem(){}},scanPayload:()=>({}),finite:Number.isFinite,setDuration(){},configure(){}};
vm.createContext(context);vm.runInContext(fs.readFileSync(process.argv[2],'utf8'),context);
vm.runInContext('sessionsSync()',context);
assert.equal(field('session-trash-empty-button').hidden,false);
assert.equal(field('session-trash-empty-button').disabled,false);
field('session-trash-empty-button').onclick();
assert.equal(field('session-empty-trash-dialog').open,true);
assert.match(field('session-empty-trash-count').textContent,/1 trashed session/);
field('session-empty-trash-confirm').onclick();
assert.equal(field('session-empty-trash-dialog').open,false);
(async()=>{
  await vm.runInContext("sessionOperation('empty-trash')",context);
  assert.deepEqual(requests,[['/api/sessions/action',{action:'empty-trash'}]]);
  context.model.state.storage.trash=[];vm.runInContext('sessionsSync()',context);
  assert.equal(field('session-trash-empty-button').hidden,true);
  assert.equal(field('session-trash-empty-button').disabled,true);
})().catch(e=>{console.error(e);process.exitCode=1;});
''',
        'sessions.js',
    )


def test_restart_marks_unfinished_jobs_interrupted(workspace):
    c, _ = workspace
    job = c.store.jobs / ('a' * 32)
    job.mkdir(parents=True)
    atomic_json(job / 'job.json', dict(id='a' * 32, state='running', action='pack'))
    assert c.store.snapshot()['jobs'][0]['state'] == 'interrupted'


def test_all_scan_modes_find_saved_frames(workspace):
    c, folder = workspace
    for prefix in ('superscan', 'hopscan', 'fullrange', 'baseline', 'bladerf', 'suite', 'okt'):
        target = folder.with_name(prefix + '-20261202-120001')
        target.mkdir()
        (target / 'capture.jsonl').write_bytes((folder / 'features-on.jsonl').read_bytes())
        assert c.detail(target.name)['live']['power'] == [-80, None, None]


def test_lifecycle_http_csrf_and_package_download(workspace):
    c, _ = workspace
    server = gui.Server(('127.0.0.1', 0), c)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = 'http://127.0.0.1:' + str(server.server_port)

    def post(path, body, kind='application/json', token=None):
        return urllib.request.urlopen(
            urllib.request.Request(
                base + path, data=body, headers={'Content-Type': kind, 'X-CSRF-Token': token or c.token}
            ),
            timeout=5,
        )

    try:
        with pytest.raises(urllib.error.HTTPError) as error:
            post('/api/sessions/save', b'{}', token='wrong')
        assert error.value.code == 403
        with post('/api/sessions/save', json.dumps(dict(session=NAME, label='Stored')).encode()) as response:
            assert json.load(response)['state'] == 'saved'
        with post('/api/sessions/action', json.dumps(dict(session=NAME, action='pack')).encode()) as response:
            packed = wait(c, json.load(response))
        with urllib.request.urlopen(base + packed['download_url']) as response:
            content = response.read()
            assert response.headers['Content-Type'] == 'application/zip'
        operation(c, 'delete')
        with post('/api/sessions/import', content, kind='application/zip') as response:
            assert response.status == 202
            assert wait(c, json.load(response))['state'] == 'completed'
        with urllib.request.urlopen(base + '/') as response:
            html = response.read().decode()
            assert '/sessions.js' in html and 'session-import' in html
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_browser_filters_and_setup_roundtrip_without_stale_schedule(tmp_path):
    from test_gui_realtime import run_js

    run_js(
        tmp_path,
        r'''
const vm=require('vm'),fs=require('fs'),assert=require('assert');
const nodes=new Map();
function field(id){if(!nodes.has(id))nodes.set(id,{value:'',options:[],dataset:{},files:[],hidden:false,disabled:false,textContent:'',childNodes:[],
 replaceChildren(...args){this.childNodes=args;},append(){},setAttribute(){},showModal(){},close(){},click(){}});return nodes.get(id);}
const memory=new Map();
const payload={device:'bladerf',workflow:'fullrange',input:'antenna',antenna:'RX2',gain:60,rate_msps:2,duration_s:600,bladerf_job:'survey',
 start_at:'2000-01-01T00:00',start_in_s:99,repeat_count:3,repeat_every_s:600,max_late_s:60};
for(const [key,id] of Object.entries({device:'device',workflow:'workflow',input:'input',antenna:'antenna',gain:'gain',rate_msps:'rate',bladerf_job:'bladerf-job'}))field(id).options=[{value:String(payload[key])}];
let configured=0,seconds=0;
const context={console,$:field,model:{state:{sessions:[]},selected:null},put:(id,value)=>field(id).textContent=value,
 document:{createDocumentFragment:()=>({append(){}}),createElement:()=>({append(){},setAttribute(){}})},
 fresh:()=>true,active:()=>false,notify(){},refresh(){},renderSessions(){},selectSession(){},request:async()=>({}),
 localStorage:{setItem:(key,value)=>memory.set(key,value),getItem:key=>memory.get(key)},
 scanPayload:()=>({...payload}),finite:Number.isFinite,setDuration:value=>seconds=value,configure:()=>configured++};
vm.createContext(context);vm.runInContext(fs.readFileSync(process.argv[2],'utf8'),context);
field('session-search').oninput({target:{value:'LOFAR'}});
assert.equal(vm.runInContext("sessionVisible({id:'fullrange-test',label:'Lofar antenna'})",context),true);
assert.equal(vm.runInContext("sessionVisible({id:'other',archived:true,label:'Lofar'})",context),false);
field('session-filter').onchange({target:{value:'archived'}});
assert.equal(vm.runInContext("sessionVisible({id:'other',archived:true,label:'Lofar'})",context),true);
field('scan-save-setup').onclick();const saved=JSON.parse(memory.get('soapyScanSetup'));
assert.equal(saved.device,'bladerf');assert.equal(saved.bladerf_job,'survey');
for(const key of ['start_at','start_in_s','repeat_count','repeat_every_s','max_late_s'])assert.equal(key in saved,false);
field('scan-load-setup').onclick();assert.equal(field('device').value,'bladerf');assert.equal(field('bladerf-job').value,'survey');
assert.equal(field('start-mode').value,'now');assert.equal(field('repeat-every').value,'0');assert.equal(seconds,600);assert.equal(configured,1);
''',
        'sessions.js',
    )


def test_offline_workbench_sessions_are_in_library_with_visuals(workspace):
    c, folder = workspace
    expert = folder.with_name('expert-20261202-120000-1234abcd')
    expert.mkdir()
    atomic_json(expert / 'job.json', dict(id=expert.name, state='completed', command='analysis:waterfall'))
    (expert / 'result.html').write_text('<script>const value=1;</script>', encoding='utf-8')
    assert any(row['id'] == expert.name for row in c.catalog())
    detail = c.detail(expert.name)
    assert detail['session']['expert']
    assert any(row['url'].endswith('/result.html') for row in detail['visuals'])
    assert operation(c, 'archive', expert.name)['state'] == 'completed'


@pytest.mark.skipif(os.name == 'nt', reason='POSIX-only: the native runner lease is a flock held by the macOS runner')
def test_native_runner_lease_prevents_session_mutation(workspace):
    c, folder = workspace
    from soapypower.gui_service import file_lock

    native = gui.Control(c.repo, c.sessions)
    with file_lock(c.sessions / '.runner.lock'):
        with pytest.raises(RuntimeError):
            native.store.action(dict(action='delete', session=NAME))
    assert folder.is_dir()
    assert operation(native, 'pack')['state'] == 'completed'


def test_root_session_alias_cannot_move_another_session(workspace):
    c, folder = workspace
    alias = folder.with_name('fullrange-20261202-120001')
    try:
        alias.symlink_to(folder, target_is_directory=True)
    except OSError:
        pytest.skip('Symlink privilege unavailable')
    with pytest.raises(ValueError):
        c.session(alias.name)
    assert [row['id'] for row in c.catalog()] == [NAME]


def test_external_preview_link_is_never_read(workspace, tmp_path):
    c, folder = workspace
    original = folder / 'features-on.jsonl'
    outside = tmp_path / 'external.jsonl'
    outside.write_bytes(original.read_bytes())
    original.unlink()
    try:
        (folder / 'superscan.jsonl').symlink_to(outside)
    except OSError:
        pytest.skip('Symlink privilege unavailable')
    assert c.detail(NAME)['live'] is None


def test_atlas_invalid_band_is_unavailable(workspace):
    c, folder = workspace
    out = folder / 'analysis/synthesis'
    out.mkdir()
    atomic_json(out / 'atlas.json', dict(t0=10, t1=20, bands=[None]))
    assert not json.loads(c.atlas(NAME))['available']


def test_cancelled_transport_cleans_up_and_releases_admission(workspace):
    c, folder = workspace
    entered = threading.Event()
    go = threading.Event()

    def worker(dest, update):
        entered.set()
        go.wait(2)
        c.store.check_cancel()
        raise AssertionError('Cancelled worker must not publish')

    answer = c.store.start('pack', NAME, worker)
    assert entered.wait(2)
    assert c.store.cancel(answer['maintenance_id'])['state'] == 'cancel_requested'
    go.set()
    assert wait(c, answer)['state'] == 'cancelled'
    assert folder.is_dir() and not c.store.active()
    assert operation(c, 'archive')['state'] == 'completed'


def test_maintenance_completion_waits_for_cleanup_and_releases_reservation(workspace):
    c, _ = workspace
    cleaning = threading.Event()
    release = threading.Event()

    def cleanup():
        cleaning.set()
        assert release.wait(5), 'cleanup was never released'

    answer = c.store.start('test', NAME, lambda dest, update: {}, cleanup=cleanup)
    try:
        assert cleaning.wait(2)
        state = next(j for j in c.store.snapshot()['jobs'] if j['id'] == answer['maintenance_id'])
        assert state['state'] == 'running'
        assert c.store.active()
        with pytest.raises(RuntimeError, match='already running'):
            c.store.action(dict(action='archive', session=NAME))
    finally:
        release.set()
    assert wait(c, answer)['state'] == 'completed'
    assert not c.store.active()
    assert operation(c, 'archive')['state'] == 'completed'


def test_snapshot_waits_for_terminal_publication_and_owner_release(workspace, monkeypatch):
    import soapypower.session_store as store

    c, _ = workspace
    published = threading.Event()
    release = threading.Event()
    snapshot_started = threading.Event()
    snapshot_done = threading.Event()
    result = []
    original = store.atomic_json

    def paused_publication(path, value):
        original(path, value)
        if value.get('state') == 'completed':
            published.set()
            assert release.wait(5), 'terminal publication was never released'

    monkeypatch.setattr(store, 'atomic_json', paused_publication)
    answer = c.store.start('test', NAME, lambda dest, update: {})

    def snapshot():
        snapshot_started.set()
        try:
            result.append(c.store.snapshot())
        finally:
            snapshot_done.set()

    reader = threading.Thread(target=snapshot)
    try:
        assert published.wait(2)
        reader.start()
        assert snapshot_started.wait(2)
        assert not snapshot_done.wait(.05), 'completion exposed before its reservation was released'
    finally:
        release.set()
        if reader.ident is not None:
            reader.join(5)
    assert snapshot_done.is_set()
    state = next(j for j in result[0]['jobs'] if j['id'] == answer['maintenance_id'])
    assert state['state'] == 'completed'
    assert not c.store.active()


def test_cleanup_failure_is_reported_and_releases_maintenance(workspace):
    c, _ = workspace

    def cleanup():
        raise OSError('staging removal failed')

    answer = c.store.start('test', NAME, lambda dest, update: {}, cleanup=cleanup)
    state = wait(c, answer)
    assert state['state'] == 'failed'
    assert 'cleanup failed' in state['error'] and 'staging removal failed' in state['error']
    assert not c.store.active()
    assert operation(c, 'archive')['state'] == 'completed'


def test_a_file_held_for_a_moment_does_not_fail_trash_or_restore(workspace):
    c, folder = workspace
    holds = 3 if os.name == 'nt' else 0  # only Windows refuses to rename a file that is open elsewhere
    real, busy = os.replace, dict(left=holds)

    def held(source, target):
        if Path(source).name in (NAME, 'session') and busy['left']:
            busy['left'] -= 1
            raise PermissionError(13, 'in use by another process')
        return real(source, target)

    with mock.patch('soapypower.filelock.os.replace', side_effect=held):
        deleted = operation(c, 'delete')
        assert deleted['state'] == 'completed', deleted
        busy['left'] = holds
        with mock.patch('soapypower.session_store.shutil.rmtree'):  # the emptied entry cannot be removed yet
            restored = operation(c, 'restore', deleted['id'])
    assert restored['state'] == 'completed' and restored['restored_session'] == NAME, restored
    assert folder.is_dir() and c.store.snapshot()['trash'] == []
