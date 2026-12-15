from __future__ import annotations

import io
import zipfile

import pytest

from app.core.errors import ValidationFailed
from app.services.knowledge import clean, extract_text, merge


def _docx(paragraphs: list[str]) -> bytes:
    ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    body = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs)
    xml = f'<?xml version="1.0"?><w:document xmlns:w="{ns}"><w:body>{body}</w:body></w:document>'
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", xml)
    return buf.getvalue()


def _pdf(text: str) -> bytes:
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    w = PdfWriter()
    page = w.add_blank_page(300, 300)
    font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                             NameObject("/Subtype"): NameObject("/Type1"),
                             NameObject("/BaseFont"): NameObject("/Helvetica")})
    page[NameObject("/Resources")] = DictionaryObject(
        {NameObject("/Font"): DictionaryObject({NameObject("/F1"): w._add_object(font)})})
    stream = DecodedStreamObject()
    stream.set_data(f"BT /F1 12 Tf 20 200 Td ({text}) Tj ET".encode())
    page[NameObject("/Contents")] = w._add_object(stream)
    buf = io.BytesIO()
    w.write(buf)
    return buf.getvalue()


def test_txt_utf8_and_cp1251() -> None:
    assert extract_text("a.txt", "Narx: 100 so'm".encode()) == "Narx: 100 so'm"
    assert extract_text("a.TXT", "Цена: 100".encode("cp1251")) == "Цена: 100"


def test_docx_paragraphs() -> None:
    assert extract_text("faq.docx", _docx(["Savol: Manzil?", "Javob: Chilonzor"])) == \
        "Savol: Manzil?\nJavob: Chilonzor"


def test_pdf_text() -> None:
    assert "Ish vaqti 9-18" in extract_text("info.pdf", _pdf("Ish vaqti 9-18"))


def test_rejects_unknown_and_empty() -> None:
    with pytest.raises(ValidationFailed):
        extract_text("a.exe", b"xx")
    with pytest.raises(ValidationFailed):
        extract_text("a.txt", b"   \n ")
    with pytest.raises(ValidationFailed):
        extract_text("a.docx", b"not a zip")


def test_clean_and_merge() -> None:
    assert clean("a  <b>\r\n\r\n\r\n\r\nc ") == "a (b)\n\nc"
    assert merge("", "x", 10) == "x"
    assert merge("old", "new", 10) == "old\n\nnew"
    with pytest.raises(ValidationFailed):
        merge("a" * 8, "b" * 5, 10)
