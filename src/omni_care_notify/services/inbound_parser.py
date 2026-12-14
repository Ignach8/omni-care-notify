"""Deterministic-first ($0) + selective AI (Tier 2 HITL) Spanish inbound message parser."""

from __future__ import annotations

import json
import logging
import re
import unicodedata
from typing import Literal

import httpx

from omni_care_notify.config import Settings
from omni_care_notify.schemas.inbound import InboundIntent, ParsedReplyResult

ParserTier = Literal["deterministic", "llm_mock", "llm_gemini", "llm_openai", "fallback"]

logger = logging.getLogger(__name__)

_PUNCT_RE = re.compile(r"[^\w\s]+", re.UNICODE)
_WHITESPACE_RE = re.compile(r"\s+")

_EXACT_CONFIRM_PHRASES = frozenset(
    {
        "si",
        "sii",
        "sip",
        "confirmo",
        "confirmado",
        "confirmada",
        "confirmar",
        "ok",
        "okay",
        "dale",
        "listo",
        "perfecto",
        "de acuerdo",
        "asisto",
        "voy",
        "estare ahi",
        "claro",
        "super",
        "genial",
        "ya",
        "si confirmo",
        "si voy",
        "si asisto",
        "todo bien",
    }
)

_EXACT_CANCEL_PHRASES = frozenset(
    {
        "cancelar",
        "cancelo",
        "anular",
        "anulo",
        "no voy",
        "no asistire",
        "no puedo asistir",
        "no puedo ir",
        "cancelar cita",
        "cancelar hora",
    }
)

_EXACT_RESCHEDULE_PHRASES = frozenset(
    {
        "reagendar",
        "reprogramar",
        "cambiar hora",
        "cambiar cita",
        "otro dia",
    }
)

_OPT_OUT_PHRASES = frozenset(
    {
        "stop",
        "baja",
        "dar de baja",
        "salir",
        "no mas mensajes",
        "desuscribir",
        "cancelar suscripcion",
        "no me escriban",
    }
)

_COMPLEXITY_GUARD_TOKENS = (
    "pero",
    "aunque",
    "porque",
    "fiebre",
    "dolor",
    "urgencia",
    "hospital",
    "clinica",
    "doctor",
    "medico",
    "mareo",
    "caida",
    "sangr",
    "presion",
    "vomito",
    "retraso",
    "atraso",
    "lunes",
    "martes",
    "miercoles",
    "jueves",
    "viernes",
    "sabado",
    "domingo",
    "tarde",
    "manana",
    "cambiar",
    "mover",
    "correr",
    "podemos",
    "puede",
)

_CLINICAL_ALERT_KEYWORDS = (
    "fiebre",
    "urgencia",
    "hospital",
    "dolor fuerte",
    "dolor agudo",
    "caida",
    "se cayo",
    "mareo",
    "desmayo",
    "vomito",
    "falta de aire",
    "ahogo",
    "sangrado",
    "presion alta",
    "pecho",
    "emergencia",
    "ambulancia",
    "enfermo",
    "enferma",
)

_RESCHEDULE_KEYWORDS = (
    "reagend",
    "reprogram",
    "cambiar",
    "mover",
    "correr",
    "otro dia",
    "otra hora",
    "proximo",
    "proxima",
    "jueves",
    "lunes",
    "martes",
    "miercoles",
    "viernes",
    "sabado",
    "en la tarde",
    "en la manana",
)

_CANCEL_KEYWORDS = (
    "cancel",
    "anular",
    "no podre",
    "no puedo ir",
    "no voy a poder",
    "suspender",
)

_LLM_SYSTEM_PROMPT = (
    "Eres un asistente de triaje administrativo para una clínica y programa de salud "
    "domiciliaria en Chile. Clasifica el mensaje de un paciente en JSON estricto con campos: "
    "intent ('confirm'|'reschedule'|'cancel'|'clinical_alert'|'unknown'), "
    "confidence (0.0-1.0), summary (resumen breve en español), "
    "suggested_action (acción sugerida para el equipo humano), "
    "extracted_preference (preferencia de fecha/hora o null), "
    "clinical_flags (lista de síntomas o alertas clínicas mencionadas). "
    "Si hay síntomas clínicos (fiebre, dolor agudo, caída, urgencia, hospitalización), "
    "prioriza intent='clinical_alert' o incluye los síntomas en clinical_flags. "
    "Responde SOLO JSON válido."
)


def _normalize_spanish(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.strip().lower())
    without_accents = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    without_punct = _PUNCT_RE.sub(" ", without_accents)
    return _WHITESPACE_RE.sub(" ", without_punct).strip()


class InboundParser:
    """Two-tier parser: Tier 1 deterministic ($0) + Tier 2 selective LLM (HITL)."""

    def __init__(
        self,
        settings: Settings,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.settings = settings
        self._http_client = http_client

    async def parse(
        self,
        *,
        text: str | None = None,
        button_payload: str | None = None,
    ) -> ParsedReplyResult:
        """Analyze an incoming WhatsApp button payload or free-text reply."""
        tier1 = self._parse_tier1_deterministic(text=text, button_payload=button_payload)
        if tier1 is not None:
            return tier1

        raw_text = (text or button_payload or "").strip()
        return await self._parse_tier2_llm(raw_text)

    def _parse_tier1_deterministic(
        self,
        *,
        text: str | None,
        button_payload: str | None,
    ) -> ParsedReplyResult | None:
        """Tier 1 ($0): Exact quick-reply payloads and unambiguous Spanish short replies."""
        if button_payload:
            payload_upper = button_payload.strip().upper()
            if payload_upper in {"CONFIRMAR", "CONFIRM", "YES"}:
                return ParsedReplyResult(
                    intent="confirm",
                    parser_tier="deterministic",
                    requires_human_escalation=False,
                    confidence=1.0,
                    summary="Paciente confirmó asistencia vía botón interactivo.",
                    suggested_action="Sin acción requerida (confirmación automática).",
                )
            if payload_upper in {"REAGENDAR", "RESCHEDULE"}:
                return ParsedReplyResult(
                    intent="reschedule",
                    parser_tier="deterministic",
                    requires_human_escalation=True,
                    confidence=1.0,
                    summary="Paciente solicitó reagendar vía botón interactivo.",
                    suggested_action=(
                        "Contactar al paciente para ofrecer nuevos horarios disponibles."
                    ),
                )
            if payload_upper in {"CANCELAR", "CANCEL"}:
                return ParsedReplyResult(
                    intent="cancel",
                    parser_tier="deterministic",
                    requires_human_escalation=False,
                    confidence=1.0,
                    summary="Paciente canceló la cita vía botón interactivo.",
                    suggested_action="Liberar bloque horario en agenda.",
                )

        if not text or not text.strip():
            return None

        raw = text.strip()
        if raw in {"👍", "👍🏻", "👍🏼", "👍🏽", "✅", "👌"}:
            return ParsedReplyResult(
                intent="confirm",
                parser_tier="deterministic",
                requires_human_escalation=False,
                confidence=1.0,
                summary="Paciente confirmó asistencia con emoji afirmativo.",
                suggested_action="Sin acción requerida (confirmación automática).",
            )

        norm = _normalize_spanish(raw)
        if not norm:
            return None

        # Opt-out always takes precedence immediately (regulatory compliance).
        if norm in _OPT_OUT_PHRASES or norm.startswith("stop ") or norm.startswith("baja "):
            return ParsedReplyResult(
                intent="opt_out",
                parser_tier="deterministic",
                requires_human_escalation=False,
                confidence=1.0,
                summary="Paciente solicitó darse de baja de notificaciones.",
                suggested_action="Contacto marcado con opted_out=true.",
            )

        # Escalate to Tier 2 if message has questions or complexity/clinical/scheduling cues.
        if "?" in raw or "¿" in raw or any(tok in norm for tok in _COMPLEXITY_GUARD_TOKENS):
            return None

        words = norm.split()
        if len(words) <= 4:
            if norm in _EXACT_CONFIRM_PHRASES:
                return ParsedReplyResult(
                    intent="confirm",
                    parser_tier="deterministic",
                    requires_human_escalation=False,
                    confidence=0.98,
                    summary="Paciente confirmó asistencia con respuesta simple en español.",
                    suggested_action="Sin acción requerida (confirmación automática).",
                )
            if norm in _EXACT_CANCEL_PHRASES:
                return ParsedReplyResult(
                    intent="cancel",
                    parser_tier="deterministic",
                    requires_human_escalation=False,
                    confidence=0.96,
                    summary="Paciente canceló la cita con instrucción directa.",
                    suggested_action=(
                        "Liberar bloque horario en agenda y verificar si requiere nueva hora."
                    ),
                )
            if norm in _EXACT_RESCHEDULE_PHRASES:
                return ParsedReplyResult(
                    intent="reschedule",
                    parser_tier="deterministic",
                    requires_human_escalation=True,
                    confidence=0.96,
                    summary="Paciente solicitó reagendar la cita.",
                    suggested_action="Ofrecer alternativas de horario al paciente.",
                )

        return None

    async def _parse_tier2_llm(self, raw_text: str) -> ParsedReplyResult:
        """Tier 2: Selective LLM classification routed ALWAYS to Human-in-the-Loop review."""
        if self.settings.mock_llm:
            intent_obj = self._mock_llm_classify(raw_text)
            tier: ParserTier = "llm_mock"
        else:
            intent_obj, tier = await self._call_live_llm(raw_text)

        return ParsedReplyResult(
            intent=intent_obj.intent,
            parser_tier=tier,
            # Safety invariant: Tier 2 NEVER mutates complex schedules blindly.
            requires_human_escalation=True,
            confidence=intent_obj.confidence,
            summary=intent_obj.summary,
            suggested_action=intent_obj.suggested_action,
            extracted_preference=intent_obj.extracted_preference,
            clinical_flags=intent_obj.clinical_flags,
        )

    @staticmethod
    def _mock_llm_classify(raw_text: str) -> InboundIntent:
        """Deterministic Spanish mock LLM classifier for zero-cost local dev and CI."""
        norm = _normalize_spanish(raw_text)
        clinical_flags = [kw for kw in _CLINICAL_ALERT_KEYWORDS if kw in norm]
        has_reschedule = any(kw in norm for kw in _RESCHEDULE_KEYWORDS)
        has_cancel = any(kw in norm for kw in _CANCEL_KEYWORDS)

        day_match = re.search(
            r"\b(lunes|martes|miercoles|jueves|viernes|sabado|domingo|manana)"
            r"(?:\s+(?:en\s+la\s+)?(manana|tarde))?\b",
            norm,
        )
        extracted_pref = day_match.group(0) if day_match else None

        if clinical_flags and has_reschedule:
            pref_note = f" (preferencia detectada: '{extracted_pref}')" if extracted_pref else ""
            return InboundIntent(
                intent="clinical_alert",
                confidence=0.92,
                summary=(
                    f"Alerta clínica ({', '.join(clinical_flags)}) con solicitud de reagendamiento"
                    f"{pref_note}."
                ),
                suggested_action=(
                    "Prioridad clínica: contactar al paciente/cuidador para evaluar estado "
                    f"y coordinar reagendamiento{pref_note}. "
                    "No modificar agenda sin confirmación humana."
                ),
                extracted_preference=extracted_pref,
                clinical_flags=clinical_flags,
            )

        if clinical_flags:
            return InboundIntent(
                intent="clinical_alert",
                confidence=0.90,
                summary=(
                    "Paciente reporta posible síntoma o alerta clínica "
                    f"({', '.join(clinical_flags)})."
                ),
                suggested_action=(
                    "Escalar de inmediato a enfermería/coordinación clínica para contactar "
                    "al paciente."
                ),
                extracted_preference=extracted_pref,
                clinical_flags=clinical_flags,
            )

        if has_reschedule:
            pref_note = f" para '{extracted_pref}'" if extracted_pref else ""
            return InboundIntent(
                intent="reschedule",
                confidence=0.88,
                summary=f"Paciente solicita cambiar horario de su atención{pref_note}.",
                suggested_action=(
                    f"Revisar disponibilidad del profesional{pref_note} y proponer bloque "
                    "al paciente."
                ),
                extracted_preference=extracted_pref,
                clinical_flags=[],
            )

        if has_cancel:
            return InboundIntent(
                intent="cancel",
                confidence=0.84,
                summary="Paciente indica que no podrá asistir y desea cancelar o suspender.",
                suggested_action="Confirmar cancelación con el paciente antes de liberar el cupo.",
                extracted_preference=None,
                clinical_flags=[],
            )

        return InboundIntent(
            intent="unknown",
            confidence=0.55,
            summary="Mensaje ambiguo o consulta administrativa fuera de reglas automáticas.",
            suggested_action=(
                "Revisar mensaje manualmente y responder al paciente dentro de la ventana de 24h."
            ),
            extracted_preference=extracted_pref,
            clinical_flags=[],
        )

    async def _call_live_llm(
        self, raw_text: str
    ) -> tuple[InboundIntent, ParserTier]:
        """Call Gemini or OpenAI endpoint with strict Pydantic parsing and safe fallback."""
        provider = self.settings.llm_provider
        try:
            if provider == "gemini" and self.settings.gemini_api_key:
                parsed = await self._call_gemini(raw_text)
                return parsed, "llm_gemini"
            if provider == "openai" and self.settings.openai_api_key:
                parsed = await self._call_openai(raw_text)
                return parsed, "llm_openai"
            logger.warning(
                "MOCK_LLM=false but API key missing for provider=%s; using local heuristic.",
                provider,
            )
            return self._mock_llm_classify(raw_text), "fallback"
        except Exception as exc:
            logger.warning(
                "Live LLM call failed (%s); falling back to safe HITL classification.",
                exc,
            )
            return self._mock_llm_classify(raw_text), "fallback"

    async def _call_gemini(self, raw_text: str) -> InboundIntent:
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self.settings.gemini_model}:generateContent"
        )
        payload = {
            "systemInstruction": {"parts": [{"text": _LLM_SYSTEM_PROMPT}]},
            "contents": [{"role": "user", "parts": [{"text": raw_text}]}],
            "generationConfig": {
                "temperature": 0.1,
                "responseMimeType": "application/json",
            },
        }
        headers = {"x-goog-api-key": self.settings.gemini_api_key or ""}
        if self._http_client is not None:
            response = await self._http_client.post(url, json=payload, headers=headers)
        else:
            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.post(url, json=payload, headers=headers)
        response.raise_for_status()
        data = response.json()
        raw_json = data["candidates"][0]["content"]["parts"][0]["text"]
        return InboundIntent.model_validate(json.loads(raw_json))

    async def _call_openai(self, raw_text: str) -> InboundIntent:
        url = "https://api.openai.com/v1/chat/completions"
        payload = {
            "model": self.settings.openai_model,
            "temperature": 0.1,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": _LLM_SYSTEM_PROMPT},
                {"role": "user", "content": raw_text},
            ],
        }
        headers = {
            "Authorization": f"Bearer {self.settings.openai_api_key}",
            "Content-Type": "application/json",
        }
        if self._http_client is not None:
            response = await self._http_client.post(url, json=payload, headers=headers)
        else:
            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.post(url, json=payload, headers=headers)
        response.raise_for_status()
        data = response.json()
        raw_json = data["choices"][0]["message"]["content"]
        return InboundIntent.model_validate(json.loads(raw_json))
