import re
from pathlib import Path

from tests.test_gui_horizon import get, server  # noqa: F401
from tests.test_gui_realtime import run_js

WEB = Path(__file__).resolve().parents[1] / 'soapypower' / 'web'


def test_atlas_fx_ids_and_script_are_wired():
    html = (WEB / 'index.html').read_text(encoding='utf-8')
    code = (WEB / 'atlas-fx.js').read_text(encoding='utf-8')
    assert '/atlas-fx.js' in html and html.index('/atlas.js') < html.index('/atlas-fx.js')
    for ident in set(re.findall(r"\$\('([\w-]+)'\)", code)):
        assert f'id="{ident}"' in html, ident
    for action in re.findall(r"data-act=\"(\w+)\"", html):
        assert action in code, action


def test_atlas_fx_script_is_served(server):  # noqa: F811
    _, url = server
    assert get(url + '/atlas-fx.js').status == 200


def test_count_up_split_and_seeds_are_pure(tmp_path):
    run_js(tmp_path, r'''
const vm=require('vm'),fs=require('fs'),assert=require('assert');
const context={document:undefined,matchMedia:()=>({matches:false})};
vm.createContext(context);vm.runInContext(fs.readFileSync(process.argv[2],'utf8'),context);
const split=vm.runInContext('atlasFxSplit',context);
assert.deepEqual({...split('12 detections')},{n:12,decimals:0,rest:' detections'});
assert.deepEqual({...split('3.25 dB')},{n:3.25,decimals:2,rest:' dB'});
assert.equal(split('n/a'),null);
const seeds=vm.runInContext('atlasFxSeeds(5)',context);
assert.equal(seeds.length,5);
assert.deepEqual(JSON.stringify(seeds),JSON.stringify(vm.runInContext('atlasFxSeeds(5)',context)));
''', 'atlas-fx.js')
