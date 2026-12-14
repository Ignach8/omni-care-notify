"""Tests for Chilean phone normalization, PHI guard, Fernet encryption, and Meta adapter."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from omni_care_notify.channels.base import QuickReplyButton, TemplateMessage, TextMessage
from omni_care_notify.channels.whatsapp_cloud import WhatsAppCloudAdapter
from omni_care_notify.core.phi_guard import PHIViolationError, assert_no_phi
from omni_care_notify.core.phone import PhoneNormalizationError, normalize_chilean_phone
from omni_care_notify.core.security import SecretBox, SecretDecryptionError
from tests.conftest import TenantFixture


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("9 1234 5678", "+56912345678"),
        ("912345678", "+56912345678"),
        ("09 1234 5678", "+56912345678"),
        ("+56 9 1234-5678", "+56912345678"),
        ("56912345678", "+56912345678"),
        ("0056 9 1234 5678", "+56912345678"),
        ("(9) 8765.4321", "+56987654321"),
        ("2 2345 6789", "+56223456789"),
        ("+56223456789", "+56223456789"),
        ("+1 (415) 555-0199", "+14155550199"),
    ],
)
def test_normalize_chilean_phone_valid(raw: str, expected: str) -> None:
    assert normalize_chilean_phone(raw) == expected


@pytest.mark.parametrize("raw", ["", "   ", "12345", "abcdef", "+56 12345", "912345678999"])
def test_normalize_chilean_phone_invalid(raw: str) -> None:
    with pytest.raises(PhoneNormalizationError):
        normalize_chilean_phone(raw)


def test_fernet_secret_box_roundtrip_and_tamper_rejection() -> None:
    key1 = Fernet.generate_key().decode("ascii")
    key2 = Fernet.generate_key().decode("ascii")
    box1 = SecretBox(key1)
    box2 = SecretBox(key2)

    token = box1.encrypt("EAAG_TOP_SECRET_META_TOKEN")
    assert token != "EAAG_TOP_SECRET_META_TOKEN"
    assert box1.decrypt(token) == "EAAG_TOP_SECRET_META_TOKEN"

    with pytest.raises(SecretDecryptionError):
        box2.decrypt(token)


@pytest.mark.parametrize(
    "bad_value",
    [
        "Control de diabetes tipo 2",
        "Sesión postoperatoria por fractura de cadera",
        "Diagnóstico CIE-10 M54.5",
        "Paciente RUT 12.345.678-9",
        "Entrega de receta médica e insulina",
        "Tratamiento oncológico",
    ],
)
def test_phi_guard_blocks_sensitive_terms_and_ruts(bad_value: str) -> None:
    with pytest.raises(PHIViolationError):
        assert_no_phi({"location_label": bad_value})


def test_phi_guard_allows_safe_operational_fields() -> None:
    assert_no_phi(
        {
            "first_name": "María",
            "tenant_name": "Kine & Health SpA",
            "professional_name": "Klgo. Matías Rojas",
            "location_label": "Av. Providencia 2140, Depto 402, Providencia",
        }
    )


def test_api_blocks_appointment_containing_phi(
    client: TestClient, tenant_a: TenantFixture
) -> None:
    scheduled = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    res = client.post(
        "/v1/appointments",
        headers={"X-API-Key": tenant_a.api_key},
        json={
            "patient": {"full_name": "Juan Pérez", "phone": "9 1234 5678"},
            "professional_name": "Klgo. Matías Rojas",
            "modality": "home_visit",
            "location_label": "Av. Irarrázaval 1000 - Control diabetes RUT 15.123.456-7",
            "scheduled_at": scheduled,
        },
    )
    assert res.status_code == 422
    assert "PHI minimization policy" in res.json()["detail"]


@pytest.mark.asyncio
async def test_whatsapp_cloud_adapter_payload_and_http_contract() -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["auth"] = request.headers.get("Authorization")
        captured["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(200, json={"messages": [{"id": "wamid.live.abc123"}]})

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as http_client:
        adapter = WhatsAppCloudAdapter(
            phone_number_id="1234567890",
            access_token="EAAG_TEST_TOKEN",
            api_version="v21.0",
            http_client=http_client,
        )
        result = await adapter.send_template(
            TemplateMessage(
                to_phone_e164="+56912345678",
                template_name="appointment_reminder_24h",
                language_code="es",
                body_params=["María", "18/05/2026", "09:30", "Klgo. Matías", "Providencia"],
                quick_reply_buttons=[
                    QuickReplyButton(index=0, payload="CONFIRMAR", label="CONFIRMAR"),
                    QuickReplyButton(index=1, payload="REAGENDAR", label="REAGENDAR"),
                ],
                fallback_text="Recordatorio",
            )
        )
        assert result.success is True
        assert result.provider_message_id == "wamid.live.abc123"
        assert captured["url"] == "https://graph.facebook.com/v21.0/1234567890/messages"
        assert captured["auth"] == "Bearer EAAG_TEST_TOKEN"
        body = captured["body"]
        assert isinstance(body, dict)
        assert body["to"] == "56912345678"
        assert body["template"]["name"] == "appointment_reminder_24h"
        assert len(body["template"]["components"]) == 3

        text_result = await adapter.send_text(
            TextMessage(to_phone_e164="+56912345678", body="Gracias por confirmar.")
        )
        assert text_result.success is True
        text_body = captured["body"]
        assert isinstance(text_body, dict)
        assert text_body["type"] == "text"
        assert text_body["text"]["body"] == "Gracias por confirmar."
