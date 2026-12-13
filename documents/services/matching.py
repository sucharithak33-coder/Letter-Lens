"""
Link a letter to a patient — beyond doubt, or not at all.

Five conditions, all of which must hold. It is a gate, not a score, so a strong NHS number cannot
make up for a surname that disagrees:

  1. exactly one distinct valid NHS number in the letter
  2. it belongs to exactly one patient on the list
  3. a *labelled* date of birth is present and agrees
  4. the patient's surname appears in the letter
  5. the text did not come from OCR (a misread digit can produce somebody else's valid number)

An NHS number alone is never enough: one transcription error away it is another real person's
identifier, and the check digit cannot tell.

Anything that fails goes to a person, with the reason, and `candidates()` ranks who it might be.
"""

import re
from dataclasses import dataclass, field

from patients import nhs
from patients.models import Patient

from . import identifiers


@dataclass
class MatchResult:
    patient: Patient | None
    evidence: str = ""
    blocked_by: str = ""
    # Each check, passed or failed, in plain English — shown when somebody asks "matched on what?".
    details: list = field(default_factory=list)


def _surname_present(surname, text):
    return re.search(rf"\b{re.escape(surname)}\b", text, re.IGNORECASE) is not None


def match(text, ocr_used=False):
    details = []

    def stop(reason):
        details.append(f"✗ {reason}")
        return MatchResult(None, blocked_by=reason, details=details)

    numbers = identifiers.nhs_numbers(text)
    if not numbers:
        return stop("No valid NHS number was found in the letter.")
    if len(numbers) > 1:
        return stop(f"The letter contains {len(numbers)} different NHS numbers.")
    details.append(f"✓ One valid NHS number in the letter: {nhs.format_display(numbers[0])}")

    patient = Patient.objects.filter(nhs_number=numbers[0]).first()
    if not patient:
        return stop(f"NHS number {nhs.format_display(numbers[0])} does not belong to anyone on the list.")
    details.append(f"✓ It belongs to {patient.full_name}")

    dobs = identifiers.dates_of_birth(text)
    if not dobs:
        return stop("No labelled date of birth was found to confirm the NHS number.")
    if patient.date_of_birth not in dobs:
        return stop("The date of birth in the letter does not match the patient with that NHS number.")
    if len(dobs) > 1:
        return stop("The letter gives more than one date of birth.")
    details.append(f"✓ Date of birth in the letter agrees: {patient.date_of_birth:%d %B %Y}")

    if not _surname_present(patient.last_name, text):
        return stop(f"The surname '{patient.last_name}' does not appear in the letter.")
    details.append(f"✓ Surname appears in the letter: {patient.last_name}")

    if ocr_used:
        return stop("The text was read by OCR, so the identifiers need checking by a person.")
    details.append("✓ The text came from the PDF itself, not from OCR")

    return MatchResult(patient, evidence="NHS number, date of birth and surname all agree.", details=details)


def candidates(text, limit=5):
    """Ranked guesses for the person matching by hand. Nothing on this path links automatically."""
    scores = {}
    for number in identifiers.nhs_numbers(text):
        for p in Patient.objects.filter(nhs_number=number):
            scores[p.pk] = scores.get(p.pk, 0) + 3
    for dob in identifiers.dates_of_birth(text):
        for p in Patient.objects.filter(date_of_birth=dob):
            scores[p.pk] = scores.get(p.pk, 0) + 2
    for name in identifiers.names(text):
        surname = name.split()[-1]
        for p in Patient.objects.filter(last_name__iexact=surname):
            scores[p.pk] = scores.get(p.pk, 0) + 1
    ranked = sorted(scores, key=scores.get, reverse=True)[:limit]
    by_id = Patient.objects.in_bulk(ranked)
    return [by_id[pk] for pk in ranked]
