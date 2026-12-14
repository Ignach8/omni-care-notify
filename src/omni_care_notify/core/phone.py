"""Chilean and international E.164 phone number normalization."""

from __future__ import annotations

import re

_NON_DIGIT_OR_PLUS = re.compile(r"[^\d+]")
_CHILEAN_9_DIGIT_PREFIXES = ("2", "3", "4", "5", "6", "7", "9")


class PhoneNormalizationError(ValueError):
    """Raised when a phone number cannot be normalized to valid E.164."""


def normalize_chilean_phone(raw_phone: str) -> str:
    """Normalize Chilean mobile/landline or international E.164 numbers to E.164.

    Examples:
        "9 1234 5678"       -> "+56912345678"
        "09 1234 5678"      -> "+56912345678"
        "+56 9 1234-5678"   -> "+56912345678"
        "56912345678"       -> "+56912345678"
        "2 2345 6789"       -> "+56223456789"
        "+1 415 555 0199"   -> "+14155550199"
    """
    if not raw_phone or not raw_phone.strip():
        raise PhoneNormalizationError("Phone number is empty.")

    cleaned = _NON_DIGIT_OR_PLUS.sub("", raw_phone.strip())
    if not cleaned:
        raise PhoneNormalizationError(f"Phone number contains no digits: {raw_phone!r}")

    has_plus = cleaned.startswith("+")
    digits = cleaned.lstrip("+")

    if "+" in digits or not digits.isdigit():
        raise PhoneNormalizationError(f"Invalid characters in phone number: {raw_phone!r}")

    # Explicit international number outside Chile (+CC...)
    if has_plus and not digits.startswith("56"):
        if 10 <= len(digits) <= 15:
            return f"+{digits}"
        raise PhoneNormalizationError(
            f"International E.164 number must have 10-15 digits: {raw_phone!r}"
        )

    # International prefix "0056..."
    if digits.startswith("0056"):
        digits = digits[2:]

    # Already prefixed with Chilean country code 56
    if digits.startswith("56"):
        subscriber = digits[2:]
        if subscriber.startswith("0") and len(subscriber) == 10:
            subscriber = subscriber[1:]
        if len(subscriber) == 9 and subscriber[0] in _CHILEAN_9_DIGIT_PREFIXES:
            return f"+56{subscriber}"
        raise PhoneNormalizationError(
            f"Chilean number after +56 must have 9 subscriber digits: {raw_phone!r}"
        )

    # Domestic Chilean format with legacy leading 0 (e.g. 09 1234 5678)
    if digits.startswith("0") and len(digits) == 10 and digits[1] in _CHILEAN_9_DIGIT_PREFIXES:
        return f"+56{digits[1:]}"

    # Domestic Chilean 9-digit mobile (9XXXXXXXX) or landline (2XXXXXXXX..7XXXXXXXX)
    if len(digits) == 9 and digits[0] in _CHILEAN_9_DIGIT_PREFIXES:
        return f"+56{digits}"

    raise PhoneNormalizationError(
        f"Could not normalize phone number to Chilean E.164 (+569XXXXXXXX): {raw_phone!r}"
    )


def to_meta_whatsapp_number(phone_e164: str) -> str:
    """Convert E.164 phone (`+56912345678`) to Meta Cloud API format (`56912345678`)."""
    normalized = normalize_chilean_phone(phone_e164)
    return normalized.lstrip("+")
