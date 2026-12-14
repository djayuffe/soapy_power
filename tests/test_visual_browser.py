"""Published visual aliases, lazy browsing, bounded pages and safe file URLs."""

import json
from pathlib import Path
import threading
import urllib.error
import urllib.request

import pytest
from soapypower import gui
from test_gui_realtime import run_js

ROOT = Path(__file__).resolve().parents[1]
NAME = 'superscan-20261202-225755'


def test_catalog_follows_published_aliases_but_not_drafts_or_external_links(tmp_path):
    folder = tmp_path / NAME
    analysis = folder / 'analysis'
    analysis.mkdir(parents=True)
    generations = analysis / '.part-01-generations'
    generation = generations / 'one'
    generation.mkdir(parents=True)
    (generation / 'plot.png').write_bytes(b'published')
    draft = generations / 'unpublished'
    draft.mkdir()
    (draft / 'draft.png').write_bytes(b'draft')
    try:
        (analysis / 'part-01').symlink_to(generation, target_is_directory=True)
    except OSError:
        pytest.skip('Symlink privilege unavailable')
    elsewhere = tmp_path / 'private'
    elsewhere.mkdir()
    (elsewhere / 'secret.png').write_bytes(b'private')
    (analysis / 'outside').symlink_to(elsewhere, target_is_directory=True)
    (generation / 'loop').symlink_to(analysis, target_is_directory=True)
    c = gui.Control(ROOT, tmp_path, queue=lambda args: 'test')
    items = c.visual_catalog(NAME)['items']
    assert [item['name'] for item in items] == ['analysis/part-01/plot.png']
    assert '/.part-' not in items[0]['url']


def test_visual_catalog_pages_beyond_the_old_200_file_limit(tmp_path):
    folder = tmp_path / NAME
    analysis = folder / 'analysis'
    analysis.mkdir(parents=True)
    for i in range(235):
        (analysis / f'figure-{i:03}.png').write_bytes(b'png')
    c = gui.Control(ROOT, tmp_path, queue=lambda args: 'test')
    assert len(c.detail(NAME)['visuals']) == 200
    first = c.visual_catalog(NAME, 0, 200)
    last = c.visual_catalog(NAME, 200, 200)
    assert first['total'] == 235 and len(last['items']) == 35
    assert not set(x['url'] for x in first['items']) & set(x['url'] for x in last['items'])
    assert not last['truncated']
    searched = c.visual_catalog(NAME, 0, 200, '234', 'image')
    assert searched['total'] == 1 and searched['items'][0]['name'].endswith('figure-234.png')


def test_viewer_http_assets_and_svg_remain_sandboxed(tmp_path):
    folder = tmp_path / NAME
    analysis = folder / 'analysis'
    analysis.mkdir(parents=True)
    (analysis / 'array.npz').write_bytes(b'numerical artifact')
    (analysis / 'events.jsonl').write_text('{}\n', encoding='utf-8')
    (analysis / 'diagnostics.log').write_text('test diagnostics', encoding='utf-8')
    (analysis / 'figure.SVG').write_text(
        '<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>', encoding='utf-8'
    )
    c = gui.Control(ROOT, tmp_path, queue=lambda args: 'test')
    server = gui.Server(('127.0.0.1', 0), c)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = 'http://127.0.0.1:' + str(server.server_port)
    try:
        with urllib.request.urlopen(base + '/api/visuals?id=' + NAME + '&limit=10') as response:
            assert len(json.load(response)['items']) == 4
        with urllib.request.urlopen(base + '/visuals.js') as response:
            assert b'visualBrowserSync' in response.read()
        with urllib.request.urlopen(base + '/files/' + NAME + '/analysis/figure.SVG') as response:
            policy = response.headers['Content-Security-Policy']
            assert policy.startswith('sandbox;') and 'allow-scripts' not in policy
        with urllib.request.urlopen(base + '/files/' + NAME + '/analysis/array.npz') as response:
            assert response.read() == b'numerical artifact'
        for name in ['events.jsonl', 'diagnostics.log']:
            with urllib.request.urlopen(base + '/files/' + NAME + '/analysis/' + name) as response:
                assert response.status == 200 and response.read()
        with pytest.raises(urllib.error.HTTPError):
            urllib.request.urlopen(base + '/api/visuals?id=../x')
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_visual_urls_types_filters_and_stale_workspaces(tmp_path):
    run_js(
        tmp_path,
        r'''
const vm=require('vm'),fs=require('fs'),assert=require('assert');
const fields=new Map();function field(id){if(!fields.has(id))fields.set(id,{value:'',textContent:'',hidden:false});return fields.get(id);}
const context={console,URL,location:{href:'http://127.0.0.1:8765/',origin:'http://127.0.0.1:8765'},model:{selected:null},
 $:field,put:(id,text)=>field(id).textContent=text,document:{body:{dataset:{view:'overview'}}}};
vm.createContext(context);const source=fs.readFileSync(process.argv[2],'utf8');vm.runInContext(source.slice(0,source.indexOf('// Binding follows')),context);
const M=vm.runInContext('visualMath',context);
assert.equal(M.kind('Figure.PNG'),'image');assert.equal(M.kind('report.html'),'html');assert.equal(M.kind('waterfall.npz'),'data');
assert.equal(M.path('https://outside.test/figure.png','session'),null);
assert.equal(M.path('/files/different/analysis/figure.png','session'),null);
assert.equal(M.path('/files/session/analysis/figure.png','session'),'/files/session/analysis/figure.png');
assert.equal(M.path('javascript:alert(1)','session'),null);
const items=[{name:'sky.png'},{name:'report.pdf'},{name:'sky.csv'}];assert.equal(M.filter(items,'SKY','image').length,1);assert.equal(M.filter(items,'','all').length,3);
// An offscreen workspace must not request assets just because the state poll ran.
context.request=()=>{throw Error('Unexpected request');};vm.runInContext('visualBrowserSync()',context);
''',
        'visuals.js',
    )


def test_pdf_page_renderer_bounds_cache_and_real_multipage_output(tmp_path):
    from soapypower import gui_visuals
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_pdf import PdfPages

    try:
        gui_visuals.executable('pdfinfo')
        gui_visuals.executable('pdftoppm')
    except ValueError:
        pytest.skip('Optional Poppler is not installed')
    document = tmp_path / NAME / 'analysis' / 'report.pdf'
    document.parent.mkdir(parents=True)
    with PdfPages(document) as pdf:
        for number in range(2):
            figure = Figure(figsize=(2, 2))
            figure.text(0.2, 0.5, f'Page {number + 1}')
            pdf.savefig(figure)
    data, pages = gui_visuals.pdf_page(document, 1)
    assert pages == 2 and data.startswith(b'\x89PNG\r\n\x1a\n')
    assert gui_visuals.pdf_page(document, 1) == (data, pages)
    assert gui_visuals.pdf_page(document, 2)[0] != data
    control = gui.Control(ROOT, tmp_path, queue=lambda args: 'test')
    server = gui.Server(('127.0.0.1', 0), control)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f'http://127.0.0.1:{server.server_port}/api/visual-page?id={NAME}'
    try:
        with urllib.request.urlopen(base + '&path=analysis/report.pdf&page=2') as response:
            assert response.headers['X-PDF-Pages'] == '2'
            assert response.read().startswith(b'\x89PNG\r\n\x1a\n')
        for path in ('../report.pdf', 'captures.json', 'analysis/report.pdf&page=3'):
            with pytest.raises(urllib.error.HTTPError):
                urllib.request.urlopen(base + '&path=' + path)
    finally:
        server.shutdown()
        server.server_close()
        thread.join()

    for page in (0, 3, 10001, True):
        with pytest.raises(ValueError):
            gui_visuals.pdf_page(document, page)
    document.write_bytes(b'bad PDF')
    with pytest.raises(ValueError):
        gui_visuals.pdf_page(document, 1)


def test_pdf_renderer_optional_dependency_error_is_actionable(monkeypatch, tmp_path):
    from soapypower import gui_visuals

    monkeypatch.setattr(gui_visuals.shutil, 'which', lambda name: None)
    monkeypatch.setattr(gui_visuals.Path, 'is_file', lambda path: False)
    with pytest.raises(ValueError, match='Open the original PDF'):
        gui_visuals.executable('pdfinfo')


def test_catalog_publication_revision_invalidates_cache_and_clamps_pages(tmp_path):
    folder = tmp_path / NAME
    analysis = folder / 'analysis'
    analysis.mkdir(parents=True)
    (analysis / 'index.html').write_text('first', encoding='utf-8')
    (analysis / 'events.jsonl').write_text('{}\n', encoding='utf-8')
    (analysis / 'readme.txt').write_text('limits', encoding='utf-8')
    c = gui.Control(ROOT, tmp_path, queue=lambda args: 'test')
    first = c.visual_catalog(NAME)
    assert first['available'] == 3
    assert c.item(folder)['report_revision'] == first['revision']
    # Updating a report without touching the session directory must still publish a new identity.
    (analysis / 'index.html').write_text('second report generation', encoding='utf-8')
    (analysis / 'new.svg').write_text('<svg/>', encoding='utf-8')
    second = c.visual_catalog(NAME, offset=200)
    assert second['revision'] != first['revision']
    assert second['available'] == 4 and second['offset'] == 0
    assert len(second['items']) == 4


def test_visual_session_link_refresh_races_and_pdf_scale(tmp_path):
    run_js(
        tmp_path,
        r'''
const vm=require('vm'),fs=require('fs'),assert=require('assert');
function element(tag='div'){return {tagName:tag.toUpperCase(),children:[],value:'',dataset:{},style:{},textContent:'',hidden:false,
 classList:{add(){},remove(){},toggle(){}},setAttribute(){},append(...nodes){this.children.push(...nodes)},replaceChildren(...nodes){this.children=nodes}};}
const fields=new Map();function field(id){if(!fields.has(id))fields.set(id,element());return fields.get(id);}
field('visual-type').value='all';
let calls=[];const pending=[];
const context={console,URL,Blob,TextDecoder,Uint8Array,AbortController,setTimeout:()=>0,clearTimeout(){},location:{href:'http://localhost/',origin:'http://localhost'},
 model:{selected:'new'},$:field,put:(id,text)=>field(id).textContent=text,document:{body:{dataset:{view:'visuals'}},createElement:element},
 request:(url,data,refresh,signal)=>{calls.push(url);return new Promise(resolve=>pending.push(resolve));},
 fetch:async(url)=>url.startsWith('/api/visual-page')?{ok:true,headers:{get:()=> '3'},blob:async()=>new Blob(['png'],{type:'image/png'})}:
 {ok:true,body:{getReader:()=>({read:async()=>({done:true}),cancel:async()=>{}})}}};
vm.createContext(context);const source=fs.readFileSync(process.argv[2],'utf8');vm.runInContext(source.slice(0,source.indexOf('// Binding follows')),context);
(async()=>{
 vm.runInContext("visualBrowser.session='old';visualBrowser.requested='/files/new/analysis/requested.csv'",context);
 const task=vm.runInContext("visualLoad('new')",context);
 pending.shift()({items:[{name:'analysis/index.html',url:'/files/new/analysis/index.html'}],total:1,available:1,offset:0,revision:'one'});
 await task;await new Promise(setImmediate);
 assert.equal(vm.runInContext('visualBrowser.selected.url',context),'/files/new/analysis/requested.csv');
 // The server can move a removed last page back into range.
 const page=vm.runInContext("visualLoad('new',200)",context);
 pending.shift()({items:[],total:0,available:0,offset:0,revision:'one'});await page;
 assert.equal(vm.runInContext('visualBrowser.offset',context),0);
 const stale=vm.runInContext("visualLoad('new')",context);context.model.selected='other';
 pending.shift()({items:[{name:'wrong.png',url:'/files/new/analysis/wrong.png'}],total:1,offset:0});await stale;
 assert.equal(vm.runInContext('visualBrowser.items.length',context),0);
 context.model.selected='new';
 await vm.runInContext("visualSelect({name:'analysis/report.pdf',url:'/files/new/analysis/report.pdf'})",context);
 vm.runInContext('visualBrowser.zoom=2;visualBrowser.fit=false',context);
 await vm.runInContext("visualSelect(visualBrowser.selected,2,true)",context);
 assert.equal(vm.runInContext('visualBrowser.zoom',context),2);assert.equal(vm.runInContext('visualBrowser.fit',context),false);
 assert.equal(vm.runInContext('visualBrowser.pdfPage',context),2);assert.equal(field('visual-pdf-page').disabled,false);
 // Leaving the workspace releases an interactive frame and makes re-entry reload it.
 vm.runInContext("visualBrowser.node={tagName:'IFRAME'};visualSuspend()",context);
 assert.equal(vm.runInContext('visualBrowser.node',context),null);
 assert.equal(vm.runInContext('visualBrowser.key',context),null);
 vm.runInContext('visualRevoke()',context);
})().catch(error=>{console.error(error);process.exitCode=1;});
''',
        'visuals.js',
    )
