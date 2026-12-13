"""Find the identifiers a letter carries: NHS numbers, a labelled date of birth, names."""

import re
from datetime import date, datetime

from patients import nhs

# 10 digits, optionally written 3-3-4 with spaces or dashes.
NHS_PATTERN = re.compile(r"(?<!\d)(\d{3})[ -]?(\d{3})[ -]?(\d{4})(?!\d)")

# Only a *labelled* date of birth counts. Letters are full of dates; picking the first one would
# usually find the clinic date.
DOB_PATTERN = re.compile(
    r"\b(?:D\.?O\.?B\.?|Date of birth|Born)\s*[:\-]?\s*"
    r"(\d{1,2}[/.\-]\d{1,2}[/.\-]\d{2,4}|\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4}|\d{4}-\d{2}-\d{2})",
    re.IGNORECASE,
)

NAME_PATTERN = re.compile(
    r"\b(?:Patient(?:\s+name)?|Name|Re)\s*[:\-]\s*(?:(?:Mr|Mrs|Ms|Miss|Mx|Dr)\.?\s+)?"
    r"([A-Z][A-Za-z'\-]+(?:\s+[A-Z][A-Za-z'\-]+){0,3})",
)

DATE_FORMATS = ["%d/%m/%Y", "%d/%m/%y", "%d.%m.%Y", "%d-%m-%Y", "%d %B %Y", "%d %b %Y", "%Y-%m-%d"]


def nhs_numbers(text):
    """Every distinct *valid* NHS number in the text, in order of first appearance."""
    seen = []
    for m in NHS_PATTERN.finditer(text or ""):
        value = "".join(m.groups())
        if nhs.is_valid(value) and value not in seen:
            seen.append(value)
    return seen


def parse_date(value):
    value = re.sub(r"\s+", " ", value.strip())
    for fmt in DATE_FORMATS:
        try:
            parsed = datetime.strptime(value, fmt).date()
        except ValueError:
            continue
        if parsed.year > date.today().year:  # '%y' guessed the wrong century
            parsed = parsed.replace(year=parsed.year - 100)
        return parsed
    return None


def dates_of_birth(text):
    found = []
    for m in DOB_PATTERN.finditer(text or ""):
        parsed = parse_date(m.group(1))
        if parsed and parsed not in found:
            found.append(parsed)
    return found


def names(text):
    found = []
    for m in NAME_PATTERN.finditer(text or ""):
        name = m.group(1).strip()
        if name not in found:
            found.append(name)
    return found
