"""NHS number handling, shared by patient registration and letter matching."""

import re

_NON_DIGITS = re.compile(r"\D")


def normalise(value):
    """'943 476 5919' -> '9434765919'. Spaces and dashes are how people write it, not part of it."""
    return _NON_DIGITS.sub("", value or "")


def is_valid(value):
    """
    The Modulus 11 check.

    It catches most single-digit typos and transpositions, but not all: a mistyped number that still
    validates belongs to somebody else. That is why matching never trusts an NHS number on its own.
    """
    digits = normalise(value)
    if len(digits) != 10:
        return False
    total = sum(int(d) * w for d, w in zip(digits[:9], range(10, 1, -1)))
    check = 11 - (total % 11)
    if check == 11:
        check = 0
    if check == 10:
        return False
    return check == int(digits[9])


def format_display(value):
    digits = normalise(value)
    if len(digits) != 10:
        return value
    return f"{digits[:3]} {digits[3:6]} {digits[6:]}"
