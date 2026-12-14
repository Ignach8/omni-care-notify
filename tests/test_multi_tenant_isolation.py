"""Strict multi-tenant data isolation and rate-limiting security tests."""

from __future__ import annotations

import io
from datetime import UTC, datetime, timedelta
from pathlib import Path

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from omni_care_notify.config import Settings
from omni_care_notify.main import create_app
from tests.conftest import TenantFixture, onboard_tenant


def test_tenant_isolation_across_all_resources(
    client: TestClient,
    tenant_a: TenantFixture,
    tenant_b: TenantFixture,
) -> None:
    scheduled = (datetime.now(UTC) + timedelta(hours=18)).isoformat()

    # Tenant A creates a home-visit appointment
    create_a = client.post(
        "/v1/appointments",
        headers={"X-API-Key": tenant_a.api_key},
        json={
            "external_ref": "SHARED-REF-001",
            "patient": {"full_name": "María González", "phone": "9 8123 4567"},
            "professional_name": "Klgo. Matías Rojas",
            "modality": "home_visit",
            "location_label": "Av. Providencia 2140",
            "dest_lat": -33.4215,
            "dest_lon": -70.6105,
            "scheduled_at": scheduled,
        },
    )
    assert create_a.status_code == 201
    appt_a_id = create_a.json()["id"]

    # Tenant B can independently register the SAME patient phone & external_ref with zero conflict
    create_b = client.post(
        "/v1/appointments",
        headers={"X-API-Key": tenant_b.api_key},
        json={
            "external_ref": "SHARED-REF-001",
            "patient": {"full_name": "María González (Muni)", "phone": "9 8123 4567"},
            "professional_name": "TENS Camila Soto",
            "modality": "home_visit",
            "location_label": "Av. Apoquindo 4800",
            "dest_lat": -33.4126,
            "dest_lon": -70.5782,
            "scheduled_at": scheduled,
        },
    )
    assert create_b.status_code == 201
    appt_b_id = create_b.json()["id"]
    assert appt_b_id != appt_a_id

    # Tenant B listing appointments NEVER sees Tenant A's appointment
    list_b = client.get("/v1/appointments", headers={"X-API-Key": tenant_b.api_key})
    assert list_b.status_code == 200
    assert [item["id"] for item in list_b.json()] == [appt_b_id]

    # Tenant B cannot read Tenant A's appointment by ID
    get_cross = client.get(
        f"/v1/appointments/{appt_a_id}",
        headers={"X-API-Key": tenant_b.api_key},
    )
    assert get_cross.status_code == 404

    # Tenant B cannot update Tenant A's appointment status
    patch_cross = client.patch(
        f"/v1/appointments/{appt_a_id}/status",
        headers={"X-API-Key": tenant_b.api_key},
        json={"status": "CANCELLED"},
    )
    assert patch_cross.status_code == 404

    # Tenant B cannot trigger /en-route for Tenant A's appointment
    en_route_cross = client.post(
        f"/v1/appointments/{appt_a_id}/en-route",
        headers={"X-API-Key": tenant_b.api_key},
        json={"override_eta_minutes": 15},
    )
    assert en_route_cross.status_code == 404

    # Create HITL escalation in Tenant A and confirm Tenant B cannot see or resolve it
    sim_a = client.post(
        "/v1/demo/simulate-inbound",
        headers={"X-API-Key": tenant_a.api_key},
        json={
            "from_phone": "+56981234567",
            "text": "mi mamá amaneció con fiebre, ¿podemos cambiarla al jueves?",
        },
    )
    assert sim_a.status_code == 200
    esc_a_id = sim_a.json()["outcomes"][0]["escalation_id"]
    assert esc_a_id is not None

    list_esc_b = client.get("/v1/escalations", headers={"X-API-Key": tenant_b.api_key})
    assert list_esc_b.status_code == 200
    assert list_esc_b.json() == []

    resolve_cross = client.post(
        f"/v1/escalations/{esc_a_id}/resolve",
        headers={"X-API-Key": tenant_b.api_key},
        json={"resolution_note": "Intento cruzado"},
    )
    assert resolve_cross.status_code == 404

    # Export Excel for Tenant B contains ONLY Tenant B's data
    export_b = client.get("/v1/export/excel", headers={"X-API-Key": tenant_b.api_key})
    assert export_b.status_code == 200
    wb = load_workbook(io.BytesIO(export_b.content))
    ws = wb["Agenda & Estados"]
    exported_ids = [ws.cell(row=r, column=1).value for r in range(2, ws.max_row + 1)]
    assert exported_ids == [appt_b_id]


def test_missing_or_invalid_api_key_rejected(client: TestClient) -> None:
    assert client.get("/v1/appointments").status_code == 401
    assert (
        client.get("/v1/appointments", headers={"X-API-Key": "invalid-key"}).status_code == 401
    )


def test_rate_limiting_enforced_on_public_endpoints(tmp_path: Path) -> None:
    strict_settings = Settings(
        environment="test",
        database_url=f"sqlite:///{(tmp_path / 'rl.db').as_posix()}",
        fernet_encryption_key=Fernet.generate_key().decode("ascii"),
        admin_bootstrap_key="rl-admin-key",
        enable_in_app_scheduler=False,
        rate_limit_requests_per_minute=2,
    )
    app = create_app(settings=strict_settings, init_db=True, start_scheduler=False)
    with TestClient(app) as rl_client:
        tenant = onboard_tenant(
            rl_client,
            admin_key="rl-admin-key",
            slug="rl-clinic",
            name="RL Clinic",
            verify_token="tok-123",
        )
        url = (
            f"/webhooks/whatsapp/{tenant.slug}"
            "?hub.mode=subscribe&hub.verify_token=tok-123&hub.challenge=ok"
        )
        assert rl_client.get(url).status_code == 200
        assert rl_client.get(url).status_code == 200
        third = rl_client.get(url)
        assert third.status_code == 429
        assert "Retry-After" in third.headers
