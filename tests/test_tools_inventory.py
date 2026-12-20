import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_every_tool_script_is_documented():
    documented = set(re.findall(r'`([a-z0-9_]+)`', (ROOT / 'docs' / 'TOOLS.md').read_text(encoding='utf-8')))
    scripts = {p.stem for p in (ROOT / 'tools').glob('*.py')}
    assert scripts - documented == set(), scripts - documented


def test_documented_tools_exist():
    names = set()
    for line in (ROOT / 'docs' / 'TOOLS.md').read_text(encoding='utf-8').splitlines():
        if line.startswith('- `'):
            names |= set(re.findall(r'`([a-z0-9_]+)`', line.split(' — ')[0]))
    scripts = {p.stem for p in (ROOT / 'tools').glob('*.py')}
    assert names - scripts - {'validate_observatory'} == set(), names - scripts


def test_every_packaged_cli_has_an_entry_point_and_a_catalog_module():
    import json

    setup = (ROOT / 'setup.py').read_text(encoding='utf-8')
    catalog = json.loads((ROOT / 'soapypower' / 'web' / 'options.json').read_text(encoding='utf-8'))
    for module in {c['module'] for c in catalog['commands']} - {'soapypower.scan_report', 'soapypower.scan_spurs'}:
        target = module.split('.')[-1]
        assert f'{target}:main' in setup or module == 'soapypower.__main__', module
