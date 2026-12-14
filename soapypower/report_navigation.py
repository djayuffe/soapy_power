"""Global pagination and contents links for standalone and automatically merged PDFs.

Optional report dependencies are imported only when called. Re-pagination removes
our old footer links and reuses their reserved margin; nested reports do not shrink
repeatedly. Page objects and imported destinations are retained.
"""

import io
import math
from pathlib import Path
import warnings


def finish_pdf(path, *, contents=False):
    try:
        from pypdf import PdfReader, PdfWriter, Transformation
        from pypdf.annotations import Link
        from pypdf.generic import ArrayObject, BooleanObject, DecodedStreamObject, NameObject, NumberObject
        from reportlab.pdfgen import canvas
    except ImportError as error:
        warnings.warn('PDF navigation unavailable: install pypdf and reportlab', RuntimeWarning)
        # first line only: reportlab's own message on Python 3.9 continues with patching instructions
        return dict(available=False, reason='needs pypdf and reportlab: ' + (str(error).splitlines() or ['missing'])[0])
    path = Path(path)
    reader = PdfReader(path)
    if not reader.pages:
        raise ValueError('cannot paginate an empty PDF')
    width, height = map(float, (reader.pages[0].mediabox.width, reader.pages[0].mediabox.height))
    sections = []
    for item in reader.outline:
        if isinstance(item, dict):
            index = reader.get_destination_page_number(item)
            if index >= 0:
                sections.append((str(item.title), index))
    if not sections:
        sections = [('Analysis', 0)]
    rows = max(1, int((height - 110) / 22))
    count = math.ceil(len(sections) / rows) if contents else 0
    writer = PdfWriter()
    if contents:
        data = io.BytesIO()
        c = canvas.Canvas(data, pagesize=(width, height))
        for start in range(0, len(sections), rows):
            c.setFillColorRGB(0.06, 0.17, 0.24)
            c.setFont('Helvetica-Bold', 20)
            c.drawString(35, height - 40, 'Report contents')
            c.setFont('Helvetica', 9)
            c.drawString(
                35, height - 58, 'Global pages; footer links return here. Satellite associations remain conditional.'
            )
            for i, (title, index) in enumerate(sections[start : start + rows]):
                size = min(11.0, (width - 125) / max(c.stringWidth(title, 'Helvetica', 1), 1))
                c.setFont('Helvetica', size)
                c.drawString(35, height - 90 - i * 22, title)
                c.drawRightString(width - 35, height - 90 - i * 22, str(index + count + 1))
            c.showPage()
        c.save()
        writer.append(PdfReader(data))
    writer.append(reader)
    if reader.metadata:
        writer.add_metadata({str(k): str(v) for k, v in reader.metadata.items() if isinstance(v, str)})
    total = len(writer.pages)
    footer_data = io.BytesIO()
    c = canvas.Canvas(footer_data)
    for i, page in enumerate(writer.pages):
        w, h = float(page.mediabox.width), float(page.mediabox.height)
        if page.get('/SoapyPowerFooter'):
            stream = DecodedStreamObject()
            stream.set_data(page.get_contents().get_data() + f'\nq 1 1 1 rg 0 0 {w} 25 re f Q\n'.encode())
            page.replace_contents(stream)
            if page.get('/Annots'):
                page[NameObject('/Annots')] = ArrayObject(
                    [r for r in page['/Annots'] if not r.get_object().get('/SoapyPowerFooterLink')]
                )
        else:
            scale = (h - 25) / h
            page.add_transformation(Transformation().scale(scale).translate(w * (1 - scale) / 2, 25))
        page[NameObject('/SoapyPowerFooter')] = BooleanObject(True)
        c.setPageSize((w, h))
        c.setFont('Helvetica', 8)
        c.setFillColorRGB(0.12, 0.3, 0.4)
        c.drawString(25, 10, 'Contents' if contents else 'Start')
        c.drawRightString(w - 25, 10, f'Page {i + 1} of {total}')
        c.showPage()
    c.save()
    for i, footer in enumerate(PdfReader(footer_data).pages):
        writer.pages[i].merge_page(footer)
        link = Link(rect=(20, 4, 85, 23), target_page_index=0)
        link[NameObject('/SoapyPowerFooterLink')] = BooleanObject(True)
        writer.add_annotation(i, link)
    if contents:
        for i, (_, index) in enumerate(sections):
            k, row = divmod(i, rows)
            scale = (height - 25) / height
            y = height - 90 - row * 22
            writer.add_annotation(
                k, Link(rect=(35, y * scale + 20, width - 35, (y + 17) * scale + 25), target_page_index=index + count)
            )
    # Older pypdf (6.17 and earlier) writes target_page_index as a bare page number, which viewers treat as
    # a remote destination: point internal links at the page objects themselves.
    for page in writer.pages:
        for ref in page.get('/Annots', []) or []:
            annotation = ref.get_object()
            dest = annotation.get('/Dest')
            if isinstance(dest, ArrayObject) and dest and isinstance(dest[0], NumberObject):
                index = int(dest[0])
                if 0 <= index < len(writer.pages):
                    dest[0] = writer.pages[index].indirect_reference
    for page in writer.pages:
        page.compress_content_streams()
    # pypdf <7 uses the former method arguments. Neither path changes pixels.
    if hasattr(writer, 'compress_identical_objects'):
        import inspect

        if 'remove_duplicates' in inspect.signature(writer.compress_identical_objects).parameters:
            writer.compress_identical_objects(remove_duplicates=True, remove_unreferenced=True)
        else:
            writer.compress_identical_objects(remove_identicals=True, remove_orphans=True)
    temp = path.with_suffix('.navigation.pdf')
    with temp.open('wb') as f:
        writer.write(f)
    temp.replace(path)
    return dict(available=True, pages=total, contents_pages=count, global_page_numbers=True)
