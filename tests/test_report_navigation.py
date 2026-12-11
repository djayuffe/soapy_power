import pytest

pytest.importorskip('pypdf')
pytest.importorskip('reportlab')
from pypdf import PdfReader, PdfWriter
from reportlab.pdfgen import canvas
from soapypower.report_navigation import finish_pdf


def test_global_navigation_keeps_destinations_and_does_not_shrink_nested_reports(tmp_path):
    path = tmp_path / 'one.pdf'
    c = canvas.Canvas(str(path), pagesize=(400, 300))
    for i in range(3):
        c.drawString(40, 40, f'BOTTOM LABEL {i}')
        c.drawString(40, 250, f'Body {i}')
        c.showPage()
    c.save()
    first = finish_pdf(path)
    assert first['pages'] == 3
    r = PdfReader(path)

    def baseline(page):
        locations = []
        page.extract_text(
            visitor_text=lambda text, cm, tm, font, size: locations.append(cm[3] * tm[5] + cm[5])
            if 'BOTTOM LABEL 0' in text
            else None
        )
        return locations

    original_position = baseline(r.pages[0])
    w = PdfWriter()
    w.append(r)
    w.add_outline_item(title='First analysis', page_number=0)
    w.add_outline_item(title='Final section', page_number=2)
    w.write(tmp_path / 'merged.pdf')
    result = finish_pdf(tmp_path / 'merged.pdf', contents=True)
    assert result['pages'] == 4 and result['contents_pages'] == 1
    r = PdfReader(tmp_path / 'merged.pdf')
    ids = {p.indirect_reference.idnum for p in r.pages}
    for i, p in enumerate(r.pages):
        assert f'Page {i + 1} of 4' in p.extract_text()
        for ref in p.get('/Annots', []):
            a = ref.get_object()
            if a.get('/Dest'):
                assert a['/Dest'][0].idnum in ids
    assert 'BOTTOM LABEL 0' in r.pages[1].extract_text()
    assert len(r.pages[1]['/Annots']) == 1
    # The original body transform remains once; only the former footer is painted over.
    assert baseline(r.pages[1]) == pytest.approx(original_position)
