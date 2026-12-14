"""Tests for Meta WhatsApp webhook GET verification challenge & POST HMAC-SHA256 signatures."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from omni_care_notify.core.security import compute_meta_signature
from tests.conftest import TenantFixture


def _sample_meta_message_payload(from_digits: str, wamid: str, text: str) -> bytes:
    payload = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "waba-1",
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "messaging_product": "whatsapp",
                            "messages": [
                                {
                                    "from": from_digits,
                                    "id": wamid,
                                    "timestamp": "1730000000",
                                    "type": "text",
                                    "text": {"body": text},
                                }
                            ],
                        },
                    }
                ],
            }
        ],
    }
    return json.dumps(payload).encode("utf-8")


def test_meta_webhook_get_challenge_valid_and_invalid(
    client: TestClient, tenant_a: TenantFixture
) -> None:
    valid = client.get(
        f"/webhooks/whatsapp/{tenant_a.slug}",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": tenant_a.verify_token,
            "hub.challenge": "9876543210",
        },
    )
    assert valid.status_code == 200
    assert valid.text == "9876543210"

    wrong_token = client.get(
        f"/webhooks/whatsapp/{tenant_a.slug}",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": "wrong-token",
            "hub.challenge": "9876543210",
        },
    )
    assert wrong_token.status_code == 403

    unknown_tenant = client.get(
        "/webhooks/whatsapp/nonexistent-tenant",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": tenant_a.verify_token,
            "hub.challenge": "9876543210",
        },
    )
    assert unknown_tenant.status_code == 403


def test_meta_webhook_post_hmac_signature_verification(
    client: TestClient,
    tenant_a: TenantFixture,
    tenant_b: TenantFixture,
) -> None:
    scheduled = (datetime.now(UTC) + timedelta(hours=20)).isoformat()
    created = client.post(
        "/v1/appointments",
        headers={"X-API-Key": tenant_a.api_key},
        json={
            "patient": {"full_name": "Sofía López", "phone": "9 5555 1111"},
            "professional_name": "Klgo. Matías Rojas",
            "modality": "in_clinic",
            "location_label": "Sucursal Providencia",
            "scheduled_at": scheduled,
        },
    )
    assert created.status_code == 201
    appt_id = created.json()["id"]

    raw_body = _sample_meta_message_payload("56955551111", "wamid.in.001", "Confirmo")

    # 1. Missing signature header -> 403
    missing = client.post(
        f"/webhooks/whatsapp/{tenant_a.slug}",
        content=raw_body,
        headers={"Content-Type": "application/json"},
    )
    assert missing.status_code == 403

    # 2. Tampered body with signature computed over original body -> 403
    valid_sig_for_original = compute_meta_signature(tenant_a.app_secret, raw_body)
    tampered = client.post(
        f"/webhooks/whatsapp/{tenant_a.slug}",
        content=raw_body.replace(b"Confirmo", b"Cancelar"),
        headers={
            "Content-Type": "application/json",
            "X-Hub-Signature-256": valid_sig_for_original,
        },
    )
    assert tampered.status_code == 403

    # 3. Signed with Tenant B's app secret against Tenant A's endpoint -> 403
    wrong_tenant_sig = compute_meta_signature(tenant_b.app_secret, raw_body)
    wrong_secret = client.post(
        f"/webhooks/whatsapp/{tenant_a.slug}",
        content=raw_body,
        headers={
            "Content-Type": "application/json",
            "X-Hub-Signature-256": wrong_tenant_sig,
        },
    )
    assert wrong_secret.status_code == 403

    # 4. Valid signature -> 200 and updates appointment to CONFIRMED
    ok = client.post(
        f"/webhooks/whatsapp/{tenant_a.slug}",
        content=raw_body,
        headers={
            "Content-Type": "application/json",
            "X-Hub-Signature-256": valid_sig_for_original,
        },
    )
    assert ok.status_code == 200
    assert ok.json()["processed_messages"] == 1
    assert ok.json()["outcomes"][0]["appointment_status"] == "CONFIRMED"

    refreshed = client.get(
        f"/v1/appointments/{appt_id}",
        headers={"X-API-Key": tenant_a.api_key},
    )
    assert refreshed.json()["status"] == "CONFIRMED"

    # 5. Replaying exact same Meta webhook wamid is deduplicated cleanly
    replay = client.post(
        f"/webhooks/whatsapp/{tenant_a.slug}",
        content=raw_body,
        headers={
            "Content-Type": "application/json",
            "X-Hub-Signature-256": valid_sig_for_original,
        },
    )
    assert replay.status_code == 200
    assert replay.json()["processed_messages"] == 0
    assert replay.json()["skipped_duplicates"] == 1


def test_meta_webhook_delivery_status_updates_message_log(
    client: TestClient, tenant_a: TenantFixture
) -> None:
    scheduled = (datetime.now(UTC) + timedelta(hours=10)).isoformat()
    created = client.post(
        "/v1/appointments",
        headers={"X-API-Key": tenant_a.api_key},
        json={
            "patient": {"full_name": "Diego Castro", "phone": "9 4444 2222"},
            "professional_name": "Klgo. Matías Rojas",
            "modality": "in_clinic",
            "location_label": "Sucursal Providencia",
            "scheduled_at": scheduled,
        },
    )
    assert created.status_code == 201
    appt_id = created.json()["id"]

    logs_before = client.get(
        f"/v1/messages?appointment_id={appt_id}",
        headers={"X-API-Key": tenant_a.api_key},
    ).json()
    provider_id = logs_before[0]["provider_message_id"]
    assert provider_id is not None

    status_payload = json.dumps(
        {
            "object": "whatsapp_business_account",
            "entry": [
                {
                    "changes": [
                        {
                            "value": {
                                "statuses": [{"id": provider_id, "status": "read"}]
                            }
                        }
                    ]
                }
            ],
        }
    ).encode("utf-8")
    sig = compute_meta_signature(tenant_a.app_secret, status_payload)
    res = client.post(
        f"/webhooks/whatsapp/{tenant_a.slug}",
        content=status_payload,
        headers={"Content-Type": "application/json", "X-Hub-Signature-256": sig},
    )
    assert res.status_code == 200
    assert res.json()["status_updates"] == 1

    logs_after = client.get(
        f"/v1/messages?appointment_id={appt_id}",
        headers={"X-API-Key": tenant_a.api_key},
    ).json()
    assert logs_after[0]["delivery_status"] == "READ"
