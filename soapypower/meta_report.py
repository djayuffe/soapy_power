"""Publish a meta-analysis: one offline page with its data, scene and charts inside, plus CSV and JSON."""
import json
from pathlib import Path

WEB = Path(__file__).with_name('web')


def script_json(value):
    """JSON that cannot end the script element it is placed in."""
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':')).replace('<', '\\u003c').replace('\u2028', '\\u2028').replace('\u2029', '\\u2029')


def page(result):
    html = (WEB / 'meta/template.html').read_text(encoding='utf-8')
    for mark, text in (('/*GPU3D*/', (WEB / 'gpu3d.js').read_text(encoding='utf-8')), ('/*SATMODEL*/', (WEB / 'satmodel.js').read_text(encoding='utf-8')), ('/*DATA*/null', script_json(result)),
                       ('/*MODELS*/null', script_json(json.loads((WEB / 'satmodel.json').read_text(encoding='utf-8')))), ('/*VIEWER*/', (WEB / 'meta/viewer.js').read_text(encoding='utf-8'))):
        if html.count(mark) != 1:
            raise ValueError('meta-analysis template is damaged')
        before, after = html.split(mark)
        html = before + text + after
    return html


def write(result, folder):
    from soapypower.meta_analysis import write_csv

    folder = Path(folder)
    (folder / 'meta-analysis.json').write_text(json.dumps(result, ensure_ascii=False, indent=1, allow_nan=False) + '\n', encoding='utf-8')
    write_csv(result, folder / 'traces.csv')
    (folder / 'index.html').write_text(page(result), encoding='utf-8')
