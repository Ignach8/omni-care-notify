"""Tests for En Route idempotency, OSRM + Santiago Haversine ETA engine, and clinician tokens."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo

import httpx
import pytest
from fastapi.testclient import TestClient

from omni_care_notify.channels.mock import mock_outbox
from omni_care_notify.services.eta import ETAService, estimate_haversine_santiago_eta
from tests.conftest import TenantFixture


def test_en_route_idempotency_sends_exactly_one_message(
    client: TestClient, tenant_a: TenantFixture
) -> None:
    scheduled = (datetime.now(UTC) + timedelta(hours=2)).isoformat()
    created = client.post(
        "/v1/appointments",
        headers={"X-API-Key": tenant_a.api_key},
        json={
            "patient": {"full_name": "Rosa Contreras", "phone": "9 6543 2109"},
            "professional_name": "Klgo. Matías Rojas",
            "modality": "home_visit",
            "location_label": "Av. Irarrázaval 3450, Ñuñoa",
            "dest_lat": -33.4547,
            "dest_lon": -70.5948,
            "scheduled_at": scheduled,
            "send_booking_confirmation": False,
        },
    )
    assert created.status_code == 201
    appt_id = created.json()["id"]
    assert len(mock_outbox.list_entries()) == 0

    # First call: Providencia -> Ñuñoa using Santiago urban Haversine fallback
    first = client.post(
        f"/v1/appointments/{appt_id}/en-route",
        headers={"X-API-Key": tenant_a.api_key},
        json={"current_lat": -33.4263, "current_lon": -70.6168},
    )
    assert first.status_code == 200
    body1 = first.json()
    assert body1["status"] == "EN_ROUTE"
    assert body1["message_sent"] is True
    assert body1["idempotent_replay"] is False
    assert body1["eta_source"] == "haversine_santiago_fallback"
    assert body1["eta_minutes"] >= 5
    expected_msg = (
        f"Hola Rosa, Klgo. Matías Rojas ya va en camino a tu domicilio. "
        f"Llegará en aprox. {body1['eta_minutes']} minutos."
    )
    assert body1["preview_text"] == expected_msg
    assert len(mock_outbox.list_entries()) == 1

    # Second call (duplicate clinician tap / webhook retry): MUST NOT send another message
    second = client.post(
        f"/v1/appointments/{appt_id}/en-route",
        headers={"X-API-Key": tenant_a.api_key},
        json={"override_eta_minutes": 45},
    )
    assert second.status_code == 200
    body2 = second.json()
    assert body2["message_sent"] is False
    assert body2["idempotent_replay"] is True
    assert body2["eta_minutes"] == body1["eta_minutes"]
    assert len(mock_outbox.list_entries()) == 1


def test_clinician_scoped_token_only_authorizes_own_appointment(
    client: TestClient, tenant_a: TenantFixture
) -> None:
    scheduled = (datetime.now(UTC) + timedelta(hours=3)).isoformat()
    a1 = client.post(
        "/v1/appointments",
        headers={"X-API-Key": tenant_a.api_key},
        json={
            "patient": {"full_name": "Elena Morales", "phone": "9 1111 2222"},
            "professional_name": "TENS Camila Soto",
            "modality": "home_visit",
            "location_label": "Av. Apoquindo 4800, Las Condes",
            "dest_lat": -33.4126,
            "dest_lon": -70.5782,
            "scheduled_at": scheduled,
            "send_booking_confirmation": False,
        },
    ).json()
    a2 = client.post(
        "/v1/appointments",
        headers={"X-API-Key": tenant_a.api_key},
        json={
            "patient": {"full_name": "Pedro Araya", "phone": "9 2222 3333"},
            "professional_name": "TENS Camila Soto",
            "modality": "home_visit",
            "location_label": "Av. Pajaritos 3120, Maipú",
            "dest_lat": -33.4946,
            "dest_lon": -70.7556,
            "scheduled_at": scheduled,
            "send_booking_confirmation": False,
        },
    ).json()

    token1 = parse_qs(urlparse(a1["clinician_url"]).query)["token"][0]

    # Token 1 cannot dispatch Appointment 2
    cross = client.post(
        f"/v1/appointments/{a2['id']}/en-route",
        headers={"X-Clinician-Token": token1},
        json={"override_eta_minutes": 18},
    )
    assert cross.status_code == 401

    # Token 1 cleanly dispatches Appointment 1
    own = client.post(
        f"/v1/appointments/{a1['id']}/en-route",
        headers={"X-Clinician-Token": token1},
        json={"override_eta_minutes": 18},
    )
    assert own.status_code == 200
    assert own.json()["eta_minutes"] == 18
    assert own.json()["eta_source"] == "manual_override"


@pytest.mark.asyncio
async def test_eta_service_uses_osrm_and_falls_back_on_error() -> None:
    def osrm_ok(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"routes": [{"duration": 900.0, "distance": 6200.0}]},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(osrm_ok)) as ok_client:
        svc = ETAService(http_client=ok_client, offline_fallback_only=False)
        res = await svc.calculate_eta(
            origin_lat=-33.4263,
            origin_lon=-70.6168,
            dest_lat=-33.4126,
            dest_lon=-70.5782,
        )
        assert res.source == "osrm"
        assert res.distance_km == 6.2
        assert res.eta_minutes == 20  # ceil(900 * 1.15 / 60) + 2 = 18 + 2

    def osrm_down(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("OSRM unreachable")

    async with httpx.AsyncClient(transport=httpx.MockTransport(osrm_down)) as down_client:
        svc_down = ETAService(http_client=down_client, offline_fallback_only=False)
        fallback = await svc_down.calculate_eta(
            origin_lat=-33.4263,
            origin_lon=-70.6168,
            dest_lat=-33.4946,
            dest_lon=-70.7556,
        )
        assert fallback.source == "haversine_santiago_fallback"
        assert fallback.eta_minutes >= 20


def test_santiago_congestion_peak_vs_offpeak() -> None:
    tz = ZoneInfo("America/Santiago")
    # Wednesday 08:30 local (morning rush hour) vs Wednesday 22:30 local (off-peak)
    peak_dt = datetime(2026, 6, 10, 8, 30, tzinfo=tz)
    offpeak_dt = datetime(2026, 6, 10, 22, 30, tzinfo=tz)

    peak_eta = estimate_haversine_santiago_eta(
        -33.4263, -70.6168, -33.4946, -70.7556, departure_time=peak_dt
    )
    offpeak_eta = estimate_haversine_santiago_eta(
        -33.4263, -70.6168, -33.4946, -70.7556, departure_time=offpeak_dt
    )
    assert peak_eta.eta_minutes > offpeak_eta.eta_minutes
