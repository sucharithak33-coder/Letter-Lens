"""
Making PDFs the app needs: a viewing copy of a Word or text letter, a cleaned copy of a PDF, and a copy
with every mark burned in.
"""

import io
from html import escape
from pathlib import Path

import fitz


def clean_pdf(pdf_bytes):
    """The same pages, rewritten: repairs a damaged cross-reference table and drops unused objects."""
    return fitz.open(stream=pdf_bytes, filetype="pdf").tobytes(garbage=3, deflate=True)


VIEW_CSS = "body { font-family: sans-serif; font-size: 10.5pt; line-height: 1.45; } p { margin: 0 0 5pt; }"


def text_to_pdf(text):
    """A plain A4 rendering of extracted text, so a Word or text letter can be viewed and marked up like a PDF."""
    paragraphs = "".join(f"<p>{escape(line) or '&nbsp;'}</p>" for line in text.splitlines())
    story = fitz.Story(html=f"<body>{paragraphs}</body>", user_css=VIEW_CSS)
    out = io.BytesIO()
    writer = fitz.DocumentWriter(out)
    rect = fitz.paper_rect("a4")
    where = rect + (50, 50, -50, -50)
    more = True
    while more:
        device = writer.begin_page(rect)
        more, _ = story.place(where)
        story.draw(device)
        writer.end_page()
    writer.close()
    return out.getvalue()


def flattened(document):
    """
    A copy of the letter with every mark burned in, for printing or sending on.

    Highlights and boxes are drawn in their colours, notes are written where they were placed, and a
    redaction is a solid black box over the words *and the text under it is removed* — a redaction
    that only covers the words is not a redaction.
    """
    document.view_file.open("rb")
    try:
        pdf = fitz.open(stream=document.view_file.read(), filetype="pdf")
    finally:
        document.view_file.close()
    for a in document.annotations.all():
        if a.page > pdf.page_count:
            continue
        page = pdf[a.page - 1]
        w, h = page.rect.width, page.rect.height
        r = fitz.Rect(a.x * w, a.y * h, (a.x + a.width) * w, (a.y + a.height) * h)
        rgb = tuple(int(a.colour.lstrip("#")[i:i + 2], 16) / 255 for i in (0, 2, 4)) if len(a.colour) == 7 else (1, 1, 0)
        if a.kind == "redact":
            page.add_redact_annot(r, fill=(0, 0, 0))
            page.apply_redactions()
        elif a.kind == "highlight":
            annot = page.add_rect_annot(r)
            annot.set_colors(stroke=None, fill=rgb)
            annot.set_opacity(0.38)
            annot.set_border(width=0)
            annot.update()
        elif a.kind == "rectangle":
            page.draw_rect(r, color=(0, 0, 0), width=1.2)
        elif a.kind == "note":
            box = fitz.Rect(r.x0, r.y0, min(w - 10, r.x0 + w * 0.32), r.y0 + 120)
            page.insert_textbox(box, a.body, fontsize=8.5, color=rgb, fontname="helv")
    return pdf.tobytes(deflate=True)
