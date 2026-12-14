"""Variable-length report text stays on the page without dropping content."""

import os

import pytest
pytest.importorskip('matplotlib')
import matplotlib
matplotlib.use('Agg')
from matplotlib import pyplot as plt
from soapypower.report_layout import figure_text


def test_wrapped_caption_preserves_words_and_respects_margin():
    fig=plt.figure(figsize=(16,9),dpi=110)
    original='Receive pattern ' + ' '.join('satellite-'+str(i) for i in range(35)) + '\n' + 'identifier'*60
    artist=figure_text(fig,.04,.915,original,fontsize=11,va='top')
    fig.canvas.draw()
    box=artist.get_window_extent(fig.canvas.get_renderer())
    assert box.x1 <= fig.bbox.width*.97+1
    assert ''.join(artist.get_text().split()) == ''.join(original.split())
    assert artist.get_text().count('\n')>1
    plt.close(fig)


def test_title_fits_one_line_without_truncating():
    fig=plt.figure(figsize=(16,9),dpi=110)
    original='A long report title with every candidate and every context preserved '*4
    artist=figure_text(fig,.04,.955,original,wrap=False,fontsize=20,va='top')
    fig.canvas.draw()
    assert artist.get_text()==original
    assert artist.get_window_extent(fig.canvas.get_renderer()).x1 <= fig.bbox.width*.97+1
    plt.close(fig)


def test_telemetry_title_is_inside_pdf_with_larger_inherited_fonts(tmp_path):
    import json,shutil,subprocess,xml.etree.ElementTree as ET
    from soapypower.report_telemetry import generate
    renderer=shutil.which('pdftotext')
    if not renderer or os.name=='nt':
        pytest.skip('Poppler is optional (the Git for Windows build exits 99 on these PDFs)')
    source=tmp_path/'raw.jsonl'
    source.write_text(''.join(json.dumps({'time_start':f'2026-12-03T00:00:{i:02}+00:00','metadata':{'value':i}})+'\n' for i in range(10)), encoding='utf-8')
    with plt.rc_context({'font.size':14}):
        generate([source],tmp_path/'report')
    target=tmp_path/'bounds.html'
    subprocess.run([renderer,'-bbox',str(tmp_path/'report/telemetry-01.pdf'),str(target)],check=True)
    pages=ET.parse(target).findall('.//{*}page')
    assert pages
    for page in pages:
        width,height=float(page.attrib['width']),float(page.attrib['height'])
        for word in page.findall('.//{*}word'):
            assert float(word.attrib['yMin'])>=0
            assert float(word.attrib['xMax'])<=width
            assert float(word.attrib['yMax'])<=height
