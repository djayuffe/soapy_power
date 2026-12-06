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

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if 'id' in a:
            self.ids.append(a['id'])
        if tag == 'img':
            self.images.append(a)
        if 'data-console-view' in a:
            self.views.append(a['data-console-view'])


def test_frontpage_keeps_controls_unique_and_no_embedded_report_images():
    html = (ROOT / 'soapypower/web/index.html').read_text(encoding='utf-8')
    page = Elements()
    page.feed(html)
    assert len(page.ids) == len(set(page.ids))
    assert not page.images
    assert {'overview', 'queue', 'sessions', 'overview sessions', 'atlas', 'satellites'} <= set(page.views)
    assert 'console.js' in html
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
