"""Turn an uploaded file into plain text for «Agent biladigan ma'lumotlar».

Free and local: .txt/.md/.csv are decoded, .docx is read from its XML (stdlib zipfile),
.pdf goes through pypdf. Nothing is sent to any outside service.
"""

from __future__ import annotations

import io
import re
import zipfile
from xml.etree import ElementTree

from app.core.errors import ValidationFailed

MAX_FILE = 10 * 1024 * 1024
TEXT_EXT = (".txt", ".md", ".csv", ".tsv")
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "utf-16", "cp1251"):
        try:
            text = data.decode(enc)
        except UnicodeDecodeError:
            continue
        if enc != "utf-16" or "\x00" not in text:
            return text
    return data.decode("utf-8", errors="replace")


def _docx(data: bytes) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            root = ElementTree.fromstring(z.read("word/document.xml"))
    except (zipfile.BadZipFile, KeyError, ElementTree.ParseError) as exc:
        raise ValidationFailed("Word faylni o'qib bo'lmadi. .docx formatida saqlang.") from exc
    lines = []
    for p in root.iter(_W + "p"):
        parts = []
        for node in p.iter():
            if node.tag == _W + "t" and node.text:
                parts.append(node.text)
            elif node.tag == _W + "tab":
                parts.append(" ")
        lines.append("".join(parts))
    return "\n".join(lines)


def _pdf(data: bytes) -> str:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(io.BytesIO(data))
        return "\n".join((page.extract_text() or "") for page in reader.pages[:200])
    except (PdfReadError, ValueError, KeyError) as exc:
        raise ValidationFailed("PDF faylni o'qib bo'lmadi.") from exc


def clean(text: str) -> str:
    """Normalise whitespace and drop characters the setting does not accept (< >)."""
    text = text.replace("<", "(").replace(">", ")").replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[^\S\n]+", " ", text)
    text = "\n".join(line.strip() for line in text.split("\n"))
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def extract_text(filename: str, data: bytes) -> str:
    name = (filename or "").lower()
    if name.endswith(TEXT_EXT):
        text = _decode(data)
    elif name.endswith(".docx"):
        text = _docx(data)
    elif name.endswith(".pdf"):
        text = _pdf(data)
    else:
        raise ValidationFailed("Faqat .txt, .md, .csv, .docx yoki .pdf fayl yuklang.")
    text = clean(text)
    if len(text) < 3:
        raise ValidationFailed("Fayl ichida matn topilmadi (rasmli PDF bo'lsa, matnini yozib yuboring).")
    return text


def merge(existing: str, added: str, limit: int) -> str:
    """Append the file's text to what is already saved, within the limit."""
    existing = (existing or "").strip()
    combined = f"{existing}\n\n{added}" if existing else added
    if len(combined) > limit:
        raise ValidationFailed(
            f"Ma'lumotlar juda ko'p: {len(combined):,} belgi, chegara {limit:,}. "
            "Faylni qisqartiring yoki eski matndan keraksizini o'chiring.".replace(",", " "))
    return combined
