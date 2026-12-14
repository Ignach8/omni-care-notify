"""Tests for Tier-1 deterministic reply parser and Tier-2 selective LLM HITL escalation."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from tests.conftest import TenantFixture


def _create_appt(client: TestClient, tenant: TenantFixture, phone: str) -> str:
    res = client.post(
        "/v1/appointments",
        headers={"X-API-Key": tenant.api_key},
        json={
            "patient": {"full_name": "Ana Torres", "phone": phone},
            "professional_name": "Klgo. Matías Rojas",
            "modality": "home_visit",
            "location_label": "Av. Providencia 1200",
            "scheduled_at": (datetime.now(UTC) + timedelta(hours=22)).isoformat(),
            "send_booking_confirmation": False,
        },
    )
    assert res.status_code == 201
    return str(res.json()["id"])


def test_deterministic_confirm_button_and_simple_spanish_keywords(
    client: TestClient, tenant_a: TenantFixture
) -> None:
    appt_id = _create_appt(client, tenant_a, "9 1010 2020")

    res = client.post(
        "/v1/demo/simulate-inbound",
        headers={"X-API-Key": tenant_a.api_key},
        json={"from_phone": "9 1010 2020", "button_payload": "CONFIRMAR", "text": "CONFIRMAR"},
    )
    assert res.status_code == 200
    outcome = res.json()["outcomes"][0]
    assert outcome["parser_tier"] == "deterministic"
    assert outcome["parsed_intent"] == "confirm"
    assert outcome["appointment_status"] == "CONFIRMED"
    assert outcome["escalation_id"] is None

    appt = client.get(
        f"/v1/appointments/{appt_id}", headers={"X-API-Key": tenant_a.api_key}
    ).json()
    assert appt["status"] == "CONFIRMED"


def test_deterministic_opt_out_sets_contact_flag(
    client: TestClient, tenant_a: TenantFixture
) -> None:
    appt_id = _create_appt(client, tenant_a, "9 2020 3030")

    res = client.post(
        "/v1/demo/simulate-inbound",
        headers={"X-API-Key": tenant_a.api_key},
        json={"from_phone": "9 2020 3030", "text": "BAJA"},
    )
    assert res.status_code == 200
    assert res.json()["outcomes"][0]["parsed_intent"] == "opt_out"

    appt = client.get(
        f"/v1/appointments/{appt_id}", headers={"X-API-Key": tenant_a.api_key}
    ).json()
    assert appt["contact"]["opted_out"] is True


def test_ambiguous_clinical_spanish_escalates_to_hitl_without_blind_mutation(
    client: TestClient, tenant_a: TenantFixture
) -> None:
    appt_id = _create_appt(client, tenant_a, "9 3030 4040")

    # Complex Spanish reply combining fever symptom + reschedule request
    reply_text = "mi mamá amaneció con fiebre, ¿podemos cambiarla al jueves en la tarde?"
    res = client.post(
        "/v1/demo/simulate-inbound",
        headers={"X-API-Key": tenant_a.api_key},
        json={"from_phone": "9 3030 4040", "text": reply_text},
    )
    assert res.status_code == 200
    outcome = res.json()["outcomes"][0]
    assert outcome["parser_tier"] == "llm_mock"
    assert outcome["parsed_intent"] == "clinical_alert"
    assert outcome["escalation_id"] is not None

    # Critical safety invariant: appointment status was NOT mutated blindly
    appt = client.get(
        f"/v1/appointments/{appt_id}", headers={"X-API-Key": tenant_a.api_key}
    ).json()
    assert appt["status"] == "BOOKED"

    # Escalation appears in PENDING queue with full contact & appointment context
    escalations = client.get(
        "/v1/escalations?status=PENDING", headers={"X-API-Key": tenant_a.api_key}
    ).json()
    assert len(escalations) == 1
    esc = escalations[0]
    assert esc["raw_patient_message"] == reply_text
    assert esc["parsed_intent"] == "clinical_alert"
    assert "jueves" in esc["suggested_action"].lower()
    assert esc["patient_name"] == "Ana Torres"
    assert esc["phone_e164"] == "+56930304040"
    assert esc["patient_phone"] == "+56930304040"
    assert esc["inbound_phone"] == "+56930304040"
    assert esc["scheduled_at"] is not None
    assert esc["professional_name"] == "Klgo. Matías Rojas"
    assert esc["modality"] == "home_visit"
    assert esc["location_label"] == "Av. Providencia 1200"
    assert esc["appointment_status"] == "BOOKED"

    # Human staff approves and resolves escalation
    resolved = client.post(
        f"/v1/escalations/{esc['id']}/resolve",
        headers={"X-API-Key": tenant_a.api_key},
        json={
            "resolution_note": "Llamamos a la hija; reagendado para jueves 16:00.",
            "new_appointment_status": "RESCHEDULE_REQUESTED",
            "reply_message": (
                "Hola Ana, confirmamos que cambiamos tu visita para el jueves a las 16:00."
            ),
        },
    )
    assert resolved.status_code == 200
    assert resolved.json()["status"] == "RESOLVED"

    appt_after = client.get(
        f"/v1/appointments/{appt_id}", headers={"X-API-Key": tenant_a.api_key}
    ).json()
    assert appt_after["status"] == "RESCHEDULE_REQUESTED"


def test_affirmative_word_with_clinical_caveat_does_not_blindly_confirm(
    client: TestClient, tenant_a: TenantFixture
) -> None:
    appt_id = _create_appt(client, tenant_a, "9 4040 5050")
    res = client.post(
        "/v1/demo/simulate-inbound",
        headers={"X-API-Key": tenant_a.api_key},
        json={"from_phone": "9 4040 5050", "text": "sí, pero tiene fiebre alta"},
    )
    assert res.status_code == 200
    outcome = res.json()["outcomes"][0]
    assert outcome["parser_tier"] == "llm_mock"
    assert outcome["parsed_intent"] == "clinical_alert"
    assert outcome["escalation_id"] is not None

    appt = client.get(
        f"/v1/appointments/{appt_id}", headers={"X-API-Key": tenant_a.api_key}
    ).json()
    assert appt["status"] == "BOOKED"


def test_unmatched_escalation_preserves_inbound_phone_and_supports_one_click_resolve(
    client: TestClient, tenant_a: TenantFixture
) -> None:
    # Unregistered phone sends an ambiguous Spanish message
    res = client.post(
        "/v1/demo/simulate-inbound",
        headers={"X-API-Key": tenant_a.api_key},
        json={"from_phone": "9 9988 7766", "text": "¿A qué hora atiende el kinesiólogo mañana?"},
    )
    assert res.status_code == 200
    esc_id = res.json()["outcomes"][0]["escalation_id"]
    assert esc_id is not None

    escalations = client.get(
        "/v1/escalations?status=PENDING", headers={"X-API-Key": tenant_a.api_key}
    ).json()
    assert len(escalations) == 1
    esc = escalations[0]
    assert esc["id"] == esc_id
    assert esc["patient_name"] is None
    assert esc["appointment_id"] is None
    assert esc["inbound_phone"] == "+56999887766"
    assert esc["phone_e164"] == "+56999887766"
    assert esc["scheduled_at"] is None

    # 1-click "Solo cerrar alerta" with omitted/null resolution_note works seamlessly
    resolved = client.post(
        f"/v1/escalations/{esc_id}/resolve",
        headers={"X-API-Key": tenant_a.api_key},
        json={"resolution_note": None, "new_appointment_status": None},
    )
    assert resolved.status_code == 200
    body = resolved.json()
    assert body["status"] == "RESOLVED"
    assert body["resolution_note"]
    assert body["inbound_phone"] == "+56999887766"
