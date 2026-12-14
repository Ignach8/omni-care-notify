"""Tests for Admin Control Panel, Clinician Mobile View, and health endpoints."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from tests.conftest import TenantFixture


def test_health_and_readiness_endpoints(client: TestClient) -> None:
    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"

    ready = client.get("/ready")
    assert ready.status_code == 200
    assert ready.json()["status"] == "ready"


def test_admin_control_panel_renders_accessible_ui(client: TestClient) -> None:
    res = client.get("/")
    assert res.status_code == 200
    html = res.text
    assert 'role="tablist"' in html
    assert 'role="region"' in html
    assert "Simulador WhatsApp" in html
    assert "Descargar Reporte Diario (.xlsx)" in html
    assert 'id="sim-patient-select"' in html
    assert 'data-sim-chip="Sí, confirmo"' in html
    assert 'data-sim-chip="BAJA"' in html
    assert "Reagendar" in html
    assert "Confirmar cita" in html
    assert "Cancelar cita" in html
    assert "Solo cerrar alerta" in html
    assert "https://wa.me/" in html
    assert 'id="toast-region"' in html


def test_clinician_mobile_view_requires_valid_token_and_renders_maps_links(
    client: TestClient, tenant_a: TenantFixture
) -> None:
    created = client.post(
        "/v1/appointments",
        headers={"X-API-Key": tenant_a.api_key},
        json={
            "patient": {"full_name": "Carmen Valenzuela", "phone": "9 7777 8888"},
            "professional_name": "Klgo. Matías Rojas",
            "modality": "home_visit",
            "location_label": "Av. Providencia 2140",
            "dest_lat": -33.4215,
            "dest_lon": -70.6105,
            "scheduled_at": (datetime.now(UTC) + timedelta(hours=4)).isoformat(),
            "send_booking_confirmation": False,
        },
    ).json()
    appt_id = created["id"]
    clinician_url = created["clinician_url"]
    assert clinician_url is not None

    # Without token -> 401 and no patient info leaked
    unauth = client.get(f"/clinician/{appt_id}")
    assert unauth.status_code == 401
    assert "Carmen" not in unauth.text
    assert "Providencia 2140" not in unauth.text

    # With tampered token -> 401
    tampered = client.get(f"/clinician/{appt_id}?token=invalid-token")
    assert tampered.status_code == 401

    # With valid signed token -> 200 with En Route CTA and Google Maps / Waze links
    ok = client.get(clinician_url)
    assert ok.status_code == 200
    assert "Carmen" in ok.text
    assert "Voy en camino (Calcular ETA y avisar)" in ok.text
    assert "https://www.google.com/maps/dir/" in ok.text
    assert "https://waze.com/ul?" in ok.text
