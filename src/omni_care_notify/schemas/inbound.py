"""Inbound WhatsApp intent parsing and demo simulation schemas."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

IntentType = Literal[
    "confirm",
    "reschedule",
    "cancel",
    "opt_out",
    "clinical_alert",
    "unknown",
]

LLMIntentType = Literal[
    "confirm",
    "reschedule",
    "cancel",
    "clinical_alert",
    "unknown",
]


class InboundIntent(BaseModel):
    """Structured Tier-2 LLM output for ambiguous Spanish patient replies."""

    intent: LLMIntentType
    confidence: float = Field(default=0.75, ge=0.0, le=1.0)
    summary: str = Field(..., min_length=2, max_length=300)
    suggested_action: str = Field(..., min_length=2, max_length=400)
    extracted_preference: str | None = Field(default=None, max_length=200)
    clinical_flags: list[str] = Field(default_factory=list)


class ParsedReplyResult(BaseModel):
    """Unified output of Tier-1 deterministic or Tier-2 LLM inbound analysis."""

    intent: IntentType
    parser_tier: Literal["deterministic", "llm_mock", "llm_gemini", "llm_openai", "fallback"]
    requires_human_escalation: bool
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    summary: str
    suggested_action: str
    extracted_preference: str | None = None
    clinical_flags: list[str] = Field(default_factory=list)


class SimulateInboundRequest(BaseModel):
    """Simulate a real incoming WhatsApp message/button tap in mock/demo mode."""

    from_phone: str = Field(..., min_length=8, max_length=32)
    text: str | None = Field(default=None, max_length=1000)
    button_payload: str | None = Field(default=None, max_length=120)


class SimulateInboundResponse(BaseModel):
    """Summary of what the inbound webhook pipeline did."""

    processed_messages: int
    skipped_duplicates: int
    outcomes: list[dict[str, str | None]]
