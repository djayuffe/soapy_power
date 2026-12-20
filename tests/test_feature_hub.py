import re
from pathlib import Path

from tests.test_gui_horizon import get, server  # noqa: F401

WEB = Path(__file__).resolve().parents[1] / 'soapypower' / 'web'


def hub_text():
    return (WEB / 'hub.js').read_text(encoding='utf-8')


def test_every_console_view_has_a_hub_entry():
    views = re.findall(r"^  (\w+): \[", (WEB / 'console.js').read_text(encoding='utf-8').split('function consoleContext')[0], re.M)
    assert len(views) >= 8
    reachable = set(re.findall(r"view: '(\w+)'", hub_text())) | {'geoqfh'}
    assert set(views) - {'overview'} <= reachable, set(views) - reachable


def test_every_geoqfh_view_has_a_hub_entry():
    ids = re.findall(r"view\(\{ id: '(\w+)'", (WEB / 'geoqfh' / 'app.js').read_text(encoding='utf-8'))
    assert len(ids) >= 13
    assert set(ids) <= set(re.findall(r"geoqfh: '(\w+)'", hub_text())), set(ids)


def test_hub_targets_exist_in_the_page():
    html = (WEB / 'index.html').read_text(encoding='utf-8')
    for ident in set(re.findall(r"(?:click|anchor): '([\w-]+)'", hub_text())):
        assert f'id="{ident}"' in html, ident
    assert '/hub.js' in html and 'id="feature-hub-groups"' in html


def test_hub_script_is_served(server):  # noqa: F811
    _, url = server
    response = get(url + '/hub.js')
    assert response.status == 200


def test_hub_observatory_modes_exist():
    modes = set(re.findall(r"\['(\w+)', '[^']+'\]", (WEB / 'observatory.js').read_text(encoding='utf-8').split('];')[0]))
    used = set(re.findall(r"mode: '(\w+)'", hub_text()))
    assert used and used <= modes, used - modes
