"""
Turn a quote into rectangles on the PDF page, or into nothing.

The words of each page are read with their positions (PyMuPDF), and the quote is matched as a
sequence of words — so it is found across a line break, a hyphen or a change of font, which a plain
string search misses.

## A highlight in the wrong place is worse than no highlight

It draws the eye to the wrong sentence, silently and confidently. So this fails by finding nothing:

  - a quote under 12 characters is not placed (too likely to occur twice by chance)
  - a quote found more than once in the letter is not placed (choosing one is a coin toss)
  - a quote spanning more than 8 lines is not placed (that is a paragraph, not a finding)

The finding is kept either way and listed beside the letter.
"""

import re
import unicodedata

import fitz

MIN_QUOTE_CHARS = 12
MAX_LINES = 8

_FOLD = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"', "–": "-", "—": "-"})
_EDGE = re.compile(r"^[^\w]+|[^\w]+$")


def _token(word):
    word = unicodedata.normalize("NFKC", word).translate(_FOLD).lower()
    return _EDGE.sub("", word)


def _tokens(text):
    return [t for t in (_token(w) for w in text.split()) if t]


def page_words(pdf):
    """[(page_number, page_rect, [(token, x0, y0, x1, y1, line_key)])] for every page."""
    pages = []
    for number, page in enumerate(pdf, start=1):
        words = []
        for x0, y0, x1, y1, word, block, line, _ in page.get_text("words"):
            t = _token(word)
            if t:
                words.append((t, x0, y0, x1, y1, (block, line)))
        pages.append((number, page.rect, words))
    return pages


def locate(pages, quote):
    """[(page, [{x, y, width, height}])] for the one place the quote occurs, or None."""
    if len(quote.strip()) < MIN_QUOTE_CHARS:
        return None
    needle = _tokens(quote)
    if not needle:
        return None
    hits = []
    for number, rect, words in pages:
        tokens = [w[0] for w in words]
        n = len(needle)
        for i in range(len(tokens) - n + 1):
            if tokens[i:i + n] == needle:
                hits.append((number, rect, words[i:i + n]))
                if len(hits) > 1:
                    return None
    if len(hits) != 1:
        return None
    number, rect, span = hits[0]

    lines = {}
    for _, x0, y0, x1, y1, key in span:
        box = lines.setdefault(key, [x0, y0, x1, y1])
        box[0], box[1], box[2], box[3] = min(box[0], x0), min(box[1], y0), max(box[2], x1), max(box[3], y1)
    if len(lines) > MAX_LINES:
        return None
    w, h = rect.width, rect.height
    boxes = [
        {"x": max(0, x0 / w - 0.002), "y": max(0, y0 / h - 0.001),
         "width": min(1, (x1 - x0) / w + 0.004), "height": min(1, (y1 - y0) / h + 0.002)}
        for x0, y0, x1, y1 in lines.values()
    ]
    return number, boxes


def open_pdf(data):
    return fitz.open(stream=data, filetype="pdf")
