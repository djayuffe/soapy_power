"""Presentation-only navigation and report assets; no receiver access."""

from pathlib import Path
from html.parser import HTMLParser
from test_gui_realtime import run_js

ROOT = Path(__file__).resolve().parents[1]


class Elements(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = []
        self.images = []
        self.views = []
        self.modes = []
        self.scripts = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if 'id' in a:
            self.ids.append(a['id'])
        if tag == 'img':
            self.images.append(a)
        if 'data-console-view' in a:
            self.views.append(a['data-console-view'])
        if 'data-observatory-mode' in a:
            self.modes.append(a['data-observatory-mode'])
        if tag == 'script' and 'src' in a:
            self.scripts.append(a['src'])


def test_frontpage_keeps_controls_unique_and_no_embedded_report_images():
    html = (ROOT / 'soapypower/web/index.html').read_text(encoding='utf-8')
    page = Elements()
    page.feed(html)
    assert len(page.ids) == len(set(page.ids))
    assert not page.images
    assert {'overview', 'queue', 'sessions', 'overview sessions', 'atlas', 'satellites', 'observatory'} <= set(page.views)
    assert 'console.js' in html
    assert page.modes == ['relief', 'spectrum', 'contrast', 'band', 'doppler', 'sky', 'phase']
    assert '/observatory.js' in page.scripts and 'observatory-nav' in page.ids
    assert 'observatory-panel' in page.ids and 'observatory-stage' in page.ids
    for control in [
        'pause-scan',
        'resume-scan',
        'retry-scan',
        'stop-scan',
        'generate-report',
        'session-pack',
        'session-import',
        'sky-polar',
        'world-map',
        'atlas-timeline',
    ]:
        assert control in page.ids
    assert html.index('class="panel activity-panel"') < html.index('class="panel spectrum-panel"')


def test_workspace_navigation_has_history_and_repaints_visible_canvas(tmp_path):
    run_js(
        tmp_path,
        r'''
const vm=require('vm'),fs=require('fs'),assert=require('assert');
const fields=new Map();function node(id){if(!fields.has(id))fields.set(id,{textContent:'',dataset:{},hidden:false,title:'',attrs:{},setAttribute(k,v){this.attrs[k]=v;},removeAttribute(k){delete this.attrs[k];}});return fields.get(id);}
const panels=['overview','queue','sessions','overview sessions','atlas','satellites'].map(view=>({dataset:{consoleView:view},hidden:false}));
const buttons=['overview','queue','sessions','atlas','satellites'].map(view=>({...node(view),dataset:{openView:view},addEventListener(){}}));
const events={};let scrolls=0,draws=0,atlases=0,skies=0,historyCalls=0;
const location={href:'http://127.0.0.1:8765/?unrelated=keep&view=sessions'};
const context={console,URL,location,model:{selected:'test',state:{sessions:[{id:'test',label:'Selected receiver'}],pending:[{id:'one'}]}},
 document:{body:{dataset:{view:'overview'}},getElementById:node,querySelector:()=>node('grid'),querySelectorAll:s=>s==='[data-console-view]'?panels:buttons},
 history:{pushState(a,b,path){historyCalls++;location.href='http://127.0.0.1:8765'+path;}},
 window:{scrollTo(){scrolls++;},addEventListener(name,fn){events[name]=fn;}},
 requestAnimationFrame:fn=>fn(),scheduleDraw:()=>draws++,atlasResize:()=>atlases++,scheduleSkyDraw:()=>skies++};
vm.createContext(context);vm.runInContext(fs.readFileSync(process.argv[2],'utf8'),context);
assert.equal(context.document.body.dataset.view,'sessions');assert.equal(historyCalls,0);
assert.equal(panels[2].hidden,false);assert.equal(panels[0].hidden,true);
assert.equal(node('workspace-selection').textContent,'Selected receiver');assert.equal(node('queue-count').textContent,'1');
vm.runInContext("setConsoleView('atlas')",context);
assert.equal(node('grid').hidden,true);assert.equal(panels[4].hidden,false);assert.equal(atlases,1);
assert.equal(historyCalls,1);assert.ok(location.href.includes('unrelated=keep'));
vm.runInContext("setConsoleView('satellites')",context);assert.equal(skies,1);
vm.runInContext("setConsoleView('overview')",context);assert.equal(draws,1);assert.equal(node('grid').hidden,false);
assert.equal(panels[0].hidden,false);assert.equal(panels[3].hidden,false);assert.equal(panels[4].hidden,true);
assert.equal(buttons[0].attrs['aria-current'],'page');assert.equal(buttons[3].attrs['aria-current'],undefined);
location.href='http://127.0.0.1:8765/?view=queue';events.popstate();assert.equal(context.document.body.dataset.view,'queue');
vm.runInContext("setConsoleView('__proto__')",context);assert.equal(context.document.body.dataset.view,'overview');
''',
        'console.js',
    )


def test_atlas_figures_are_original_links_without_image_requests(tmp_path):
    # Exercise the real asset builder while suppressing unrelated DOM initialization.
    run_js(
        tmp_path,
        r'''
const vm=require('vm'),fs=require('fs'),assert=require('assert');
const container={children:[],replaceChildren(...children){this.children=children;}};
const context={console,$:()=>container,document:{createElement(tag){assert.notEqual(tag,'img');return{tag,children:[],append(...items){this.children.push(...items);}};}}};
vm.createContext(context);
const source=fs.readFileSync(process.argv[2],'utf8');
vm.runInContext(source.slice(0,source.indexOf("if (typeof document !== 'undefined'")),context);
vm.runInContext("atlasUI.base='/files/session/analysis/synthesis/';atlasPages({pages:['synthesis_1_census.png','synthesis_3_link.png','other.png']})",context);
assert.equal(container.children.length,2);assert.ok(container.children[0].href.endsWith('synthesis_1_census.png'));
assert.equal(container.children[0].target,'_blank');assert.equal(container.children[0].children[0].textContent,'Census');
''',
        'atlas.js',
    )


def test_report_gallery_pairs_formats_and_preserves_focused_links(tmp_path):
    run_js(
        tmp_path,
        r'''
const vm=require('vm'),fs=require('fs'),assert=require('assert');
let replacements=0;
function element(tag){return{tag,children:[],textContent:'',dataset:{},append(...x){this.children.push(...x);},setAttribute(){},replaceChildren(...x){replacements++;this.children=x;},get childNodes(){return this.children;}};}
const root=element('div');
let opened=null;const context={console,$:()=>root,document:{createElement:element},setConsoleView:view=>opened=view};
vm.createContext(context);const source=fs.readFileSync(process.argv[2],'utf8');
vm.runInContext(source.slice(source.indexOf('function sessionsVisuals(detail)'),source.indexOf("$('session-filter').onchange")),context);
const detail={session:{id:'test'},visuals:[{name:'analysis/test_figure.png',url:'/files/test/analysis/test_figure.png'},
{name:'analysis/test_figure.pdf',url:'/files/test/analysis/test_figure.pdf'},{name:'analysis/index.html',url:'/files/test/analysis/index.html'},
{name:'analysis/result.csv',url:'/files/test/analysis/result.csv'},{name:'bad.html',url:'javascript:alert(1)'}]};
context.detail=detail;vm.runInContext('sessionsVisuals(detail)',context);
assert.equal(root.children.length,4);assert.deepEqual(root.children.slice(0,3).map(n=>n.children[0].textContent),['Reports','Figures','Data exports']);
assert.equal(root.children[3].textContent,'Browse all report files');root.children[3].onclick();assert.equal(opened,'visuals');
assert.equal(root.children[1].children[1].children[1].children.length,2);
const before=replacements;vm.runInContext('sessionsVisuals(detail)',context);assert.equal(replacements,before);
''',
        'sessions.js',
    )


def test_prediction_labels_do_not_overlap_or_leave_the_plot(tmp_path):
    run_js(
        tmp_path,
        r'''
const vm=require('vm'),fs=require('fs'),assert=require('assert');
const context={console};vm.createContext(context);
const source=fs.readFileSync(process.argv[2],'utf8');
vm.runInContext(source.slice(source.indexOf('function satelliteLabelLayout'),source.indexOf('function drawSatelliteOverlay')),context);
context.markers=Array.from({length:8},(_,i)=>({name:'Crowded satellite '+i,x:950}));
const labels=vm.runInContext('satelliteLabelLayout(markers, 40, 1000, text=>text.length*6)',context);
assert.equal(labels.length,4);
for(const label of labels){assert.ok(label.x>=40);assert.ok(label.x+label.width<=1000);}
for(const a of labels)for(const b of labels)if(a!==b&&a.lane===b.lane)assert.ok(a.x+a.width<b.x||b.x+b.width<a.x);
const narrow=vm.runInContext('satelliteLabelLayout(markers, 0, 140, text=>text.length*6)',context);
assert.ok(narrow.length);assert.ok(narrow.every(label=>label.width<=136));
''',
        'satellites.js',
    )


def test_observatory_menu_links_all_seven_modes_and_guards_paths(tmp_path):
    run_js(
        tmp_path,
        r'''
const vm=require('vm'),fs=require('fs'),assert=require('assert');
const modes=['relief','spectrum','contrast','band','doppler','sky','phase'];
const buttons=modes.map(mode=>({dataset:{observatoryMode:mode},disabled:true,attrs:{},classes:new Set(),
  classList:{toggle(name,on){if(on)this.owner.classes.add(name);else this.owner.classes.delete(name);}},
  setAttribute(k,v){this.attrs[k]=v;},addEventListener(name,fn){this.onclick=fn;}}));
for(const b of buttons)b.classList.owner=b;
const nodes=new Map();
function node(id){if(!nodes.has(id))nodes.set(id,{id,textContent:'',hidden:false,attrs:{},children:[],
  setAttribute(k,v){this.attrs[k]=v;},removeAttribute(k){delete this.attrs[k];},
  replaceChildren(...x){this.children=x;},contains(x){return this.children.includes(x);},
  addEventListener(){}});return nodes.get(id);}
const stage=node('observatory-stage');
const frames=[];
const context={console,URL,$:node,location:{href:'http://127.0.0.1:8765/',origin:'http://127.0.0.1:8765'},
  model:{selected:'session-1',state:{sessions:[
    {id:'session-1',observatory_url:'/files/session-1/analysis/observatory/index.html'},
    {id:'bad-path',observatory_url:'/files/session-1/../private/analysis/observatory/index.html'},
    {id:'other-origin',observatory_url:'https://example.com/files/session-1/analysis/observatory/index.html'},
    {id:'no-report'}]}},
  setConsoleView(){},
  document:{body:{dataset:{view:'observatory'}},getElementById:node,
    querySelectorAll:selector=>selector==='[data-observatory-mode]'?buttons:[],
    createElement:tag=>{const f={tag,attrs:{},textContent:'',setAttribute(k,v){this.attrs[k]=v;}};if(tag==='iframe')frames.push(f);else assert.equal(tag,'div');return f;}}};
vm.createContext(context);
vm.runInContext(fs.readFileSync(process.argv[2],'utf8'),context);
assert.equal(vm.runInContext("observatoryURL('session-1','doppler')",context),'/files/session-1/analysis/observatory/index.html?mode=doppler');
assert.equal(vm.runInContext("observatoryURL('session-1','not-a-mode')",context),'/files/session-1/analysis/observatory/index.html?mode=relief');
assert.equal(vm.runInContext("observatoryURL('bad-path','doppler')",context),null);
assert.equal(vm.runInContext("observatoryURL('other-origin','doppler')",context),null);
assert.equal(vm.runInContext("observatoryURL('no-report','doppler')",context),null);
assert.equal(vm.runInContext("observatoryURL('missing','doppler')",context),null);
vm.runInContext('observatorySync(true)',context);
assert.equal(frames.length,1);assert.equal(frames[0].src,'/files/session-1/analysis/observatory/index.html?mode=relief');
assert.equal(frames[0].attrs.sandbox,'allow-scripts allow-downloads');
assert.equal(node('observatory-open').href,'/files/session-1/analysis/observatory/index.html?mode=relief');
assert.equal(node('observatory-open').hidden,false);
assert.ok(buttons.every(b=>!b.disabled));
assert.equal(buttons[0].attrs['aria-pressed'],'true');assert.equal(buttons[4].attrs['aria-pressed'],'false');
buttons[4].onclick();
assert.equal(frames.length,2);assert.equal(frames[1].src,'/files/session-1/analysis/observatory/index.html?mode=doppler');
assert.equal(buttons[4].attrs['aria-pressed'],'true');assert.equal(buttons[0].attrs['aria-pressed'],'false');
assert.equal(stage.children[0],frames[1]);
frames[1].onload();
assert.match(node('observatory-status').textContent,/Doppler evidence/);
assert.match(node('observatory-subtitle').textContent,/Doppler evidence/);
vm.runInContext("observatorySetMode('bad-mode')",context);assert.equal(frames.length,2);
context.model.selected='no-report';vm.runInContext('observatorySync(true)',context);
assert.equal(node('observatory-open').hidden,true);assert.ok(buttons.every(b=>b.disabled));
assert.match(node('observatory-status').textContent,/Observatory unavailable/);
assert.equal(stage.children.length,1);assert.match(stage.children[0].textContent,/No published observatory report/);
vm.runInContext('observatorySuspend()',context);assert.equal(stage.children.length,0);
''',
        'observatory.js',
    )


def test_geoqfh_is_a_console_view_in_the_same_workspace_as_the_other_menus():
    html = (ROOT / 'soapypower/web/index.html').read_text(encoding='utf-8')
    page = Elements()
    page.feed(html)
    assert 'geoqfh' in page.views and 'geoqfh-frame' in page.ids
    # a workspace button like Overview or SatNOGS, not a link that opens a new tab
    assert 'id="geoqfh-nav" data-open-view="geoqfh"' in html
    assert '<iframe id="geoqfh-frame"' in html and 'data-src="/geoqfh/"' in html
    console = (ROOT / 'soapypower/web/console.js').read_text(encoding='utf-8')
    assert "geoqfh: ['GeoQFH'" in console and "view === 'geoqfh'" in console
    # the embedded page must leave the frame when it hands a pass to the scan form
    assert '(window.top || window).location.assign' in (ROOT / 'soapypower/web/geoqfh/app.js').read_text(encoding='utf-8')


def test_theme_follows_system_and_remembers_the_choice(tmp_path):
    run_js(
        tmp_path,
        r'''
const vm=require('vm'),fs=require('fs'),assert=require('assert');
function makeContext(stored,dark){
  const store=new Map(stored?[['soapy-theme',stored]]:[]);const handlers={};const events=[];
  const root={dataset:{}};const doc={documentElement:root,getElementById:()=>null,addEventListener(n,f){handlers[n]=f;}};
  const query={matches:dark,addEventListener(n,f){handlers.media=f;}};
  const win={dispatchEvent(e){events.push(e.detail);},matchMedia:()=>query};
  const ctx={window:win,document:doc,localStorage:{getItem:k=>store.has(k)?store.get(k):null,setItem:(k,v)=>store.set(k,v)},matchMedia:()=>query,CustomEvent:function(n,o){this.detail=o.detail;}};
  win.window=win;vm.createContext(ctx);vm.runInContext(fs.readFileSync('soapypower/web/theme.js','utf8'),ctx);
  return {ctx,root,store,events,handlers,query};
}
let t=makeContext(null,true);
assert.equal(t.root.dataset.theme,'dark');assert.equal(t.root.dataset.themeMode,'auto');
t.query.matches=false;t.handlers.media();t.handlers.DOMContentLoaded&&0;
let a=makeContext(null,false);assert.equal(a.root.dataset.theme,'light');
a.ctx.window.soapyTheme.set('dark');assert.equal(a.root.dataset.theme,'dark');assert.equal(a.store.get('soapy-theme'),'dark');
a.ctx.window.soapyTheme.set('bogus');assert.equal(a.root.dataset.theme,'dark');
assert.equal(makeContext('light',true).root.dataset.theme,'light');
assert.equal(makeContext('nonsense',true).root.dataset.theme,'dark');
const c=makeContext(null,false);c.ctx.window.soapyTheme.cycle();assert.equal(c.ctx.window.soapyTheme.mode,'light');
c.ctx.window.soapyTheme.cycle();assert.equal(c.ctx.window.soapyTheme.mode,'dark');c.ctx.window.soapyTheme.cycle();assert.equal(c.ctx.window.soapyTheme.mode,'auto');
''',
        'theme.js',
    )
