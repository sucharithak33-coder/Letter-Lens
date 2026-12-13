"""
Turn a stored attachment into plain text.

PDF via PyMuPDF, Word via python-docx (paragraphs *and* tables — clinic letters put the patient
banner in a table more often than not). OCR is used only for a PDF page with no text layer, and only
if Tesseract is installed; without it that page yields nothing and the letter goes to a person.
"""

import io
import logging
from dataclasses import dataclass

logger = logging.getLogger(__name__)

# A page with less text than this is treated as an image.
MIN_PAGE_CHARS = 20


@dataclass
class Extracted:
    text: str
    page_count: int | None = None
    ocr_used: bool = False
    note: str = ""


def _ocr_page(page):
    try:
        import pytesseract
        from PIL import Image
    except ImportError:
        return None
    try:
        pix = page.get_pixmap(dpi=300)
        image = Image.open(io.BytesIO(pix.tobytes("png")))
        return pytesseract.image_to_string(image)
    except Exception as exc:  # noqa: BLE001 - tesseract binary missing or failed: fall back to "no text"
        logger.info("OCR unavailable: %s", exc)
        return None


def from_pdf(data):
    import fitz

    try:
        pdf = fitz.open(stream=data, filetype="pdf")
    except Exception as exc:  # noqa: BLE001 - a truncated or corrupt PDF is an exception, not a crash
        return Extracted("", note=f"The PDF could not be opened ({exc.__class__.__name__}). It may be damaged.")
    pages, ocr_used, unread = [], False, 0
    for page in pdf:
        text = page.get_text("text")
        if len(text.strip()) < MIN_PAGE_CHARS:
            ocr = _ocr_page(page)
            if ocr:
                text, ocr_used = ocr, True
            else:
                unread += 1
        pages.append(text)
    note = ""
    if unread:
        note = f"{unread} page(s) have no text layer and OCR is not available."
    return Extracted("\n".join(pages).strip(), page_count=pdf.page_count, ocr_used=ocr_used, note=note)


def from_docx(data):
    import docx

    try:
        d = docx.Document(io.BytesIO(data))
    except Exception as exc:  # noqa: BLE001
        return Extracted("", note=f"The Word file could not be opened ({exc.__class__.__name__}).")
    parts = [p.text for p in d.paragraphs]
    for table in d.tables:
        for row in table.rows:
            parts.append(" | ".join(cell.text.strip() for cell in row.cells))
    return Extracted("\n".join(parts).strip())


def unreadable(text):
    """
    True when extracted "text" is mostly control characters — what a PDF whose font tables were
    damaged in transfer gives back. A model can sometimes guess what such a letter says, but its
    quotes can never be found in it, so it belongs with a person, like a scan.
    """
    sample = text[:5000]
    if not sample.strip():
        return False
    bad = sum(1 for c in sample if (ord(c) < 32 and c not in "\n\r\t") or c == "\ufffd")
    return bad / len(sample) > 0.1


def extract(data, mime_type):
    if mime_type == "application/pdf":
        result = from_pdf(data)
        if unreadable(result.text):
            return Extracted("", page_count=result.page_count,
                             note="The text in this PDF is damaged and cannot be read reliably. Open the original.")
        return result
    if mime_type.endswith("wordprocessingml.document"):
        return from_docx(data)
    if mime_type.startswith("text/"):
        return Extracted(data.decode("utf-8", errors="replace").strip())
    return Extracted("", note=f"No reader for {mime_type}.")
