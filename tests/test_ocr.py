from unittest.mock import patch
from io import BytesIO
from pypdf import PdfWriter
from berja.importers import file_drafts

def test_blank_pdf_ocr():
    writer=PdfWriter()
    writer.add_blank_page(width=200,height=200)
    stream=BytesIO()
    writer.write(stream)
    with patch("berja.ocr.recognize_page",return_value="DTH hammer 123") as ocr:
        drafts=list(file_drafts("pdf",stream.getvalue()))
    assert drafts[0].raw["text"]=="DTH hammer 123"
    assert drafts[0].raw["method"]=="ocr"
    assert drafts[0].payload=={}
    ocr.assert_called_once()
