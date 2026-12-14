"""Strict PHI / sensitive clinical keyword guard for outbound messaging."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping, Sequence


class PHIViolationError(ValueError):
    """Raised when outbound content contains prohibited PHI or clinical terms."""

    def __init__(self, category: str, field_name: str | None = None) -> None:
        self.category = category
        self.field_name = field_name
        target = f" in field '{field_name}'" if field_name else ""
        super().__init__(
            f"Outbound message blocked by PHI minimization policy ({category}{target})."
        )


# Accent-folded clinical/diagnostic terms that must NEVER leave via WhatsApp templates.
_BLOCKED_CLINICAL_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"\bdiagnos\w*",
        r"\bpatolog\w*",
        r"\bcancer\w*",
        r"\btumor\w*",
        r"\bmetastas\w*",
        r"\boncolog\w*",
        r"\bquimioterap\w*",
        r"\bradioterap\w*",
        r"\bbiopsia\w*",
        r"\bvih\b",
        r"\bhiv\b",
        r"\bsida\b",
        r"\baids\b",
        r"\besquizofren\w*",
        r"\bdepresion\w*",
        r"\bpsiquiatr\w*",
        r"\bbipolar\w*",
        r"\bsuicid\w*",
        r"\bdiabetes\b",
        r"\bhipertension\b",
        r"\binsulin\w*",
        r"\bhemoglobina\b",
        r"\bfractur\w*",
        r"\bcirugia\w*",
        r"\bpostoperatori\w*",
        r"\bhernia\w*",
        r"\bartrosis\b",
        r"\blumbago\b",
        r"\bescoliosis\b",
        r"\bacv\b",
        r"\binfarto\b",
        r"\bembaraz\w*",
        r"\baborto\w*",
        r"\bficha\s+clinica\b",
        r"\bepicrisis\b",
        r"\breceta\s+medica\b",
        r"\bmedicament\w*",
        r"\bfarmac\w*",
        r"\bantidepresiv\w*",
        r"\bantibiotic\w*",
        r"\bcie[\s-]?10\b",
        r"\bicd[\s-]?10\b",
        r"\bmg/dl\b",
        r"\bmmhg\b",
        r"\bexamen\s+de\s+sangre\b",
    )
)

# Chilean national ID (RUT) pattern: e.g., 12.345.678-9, 12345678-K, 9.876.543-0
_CHILEAN_RUT_PATTERN = re.compile(r"\b\d{1,2}\.?\d{3}\.?\d{3}-[\dkK]\b")
_RUT_LABEL_PATTERN = re.compile(r"\brut\b[:\s]*\d{7,8}", re.IGNORECASE)


def _fold_accents(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def detect_phi_violation(text: str) -> str | None:
    """Return violation category if `text` contains prohibited PHI, otherwise None."""
    if not text:
        return None
    if _CHILEAN_RUT_PATTERN.search(text) or _RUT_LABEL_PATTERN.search(text):
        return "national_id_rut"

    folded = _fold_accents(text)
    for pattern in _BLOCKED_CLINICAL_PATTERNS:
        if pattern.search(folded):
            return "clinical_diagnosis_or_phi"
    return None


def assert_no_phi(payload: Mapping[str, str] | Sequence[str]) -> None:
    """Validate every outbound text variable against PHI minimization rules."""
    if isinstance(payload, Mapping):
        for field_name, value in payload.items():
            category = detect_phi_violation(str(value))
            if category is not None:
                raise PHIViolationError(category=category, field_name=field_name)
    else:
        for idx, value in enumerate(payload):
            category = detect_phi_violation(str(value))
            if category is not None:
                raise PHIViolationError(category=category, field_name=f"param_{idx}")
