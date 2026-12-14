"""Shared pytest fixtures providing isolated SQLite DBs, mock outbox, and test tenants."""

from __future__ import annotations

from collections.abc import Generator
from dataclasses import dataclass
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from omni_care_notify.channels.mock import mock_outbox
from omni_care_notify.config import Settings
from omni_care_notify.main import create_app


@dataclass(frozen=True)
class TenantFixture:
    id: str
    slug: str
    name: str
    api_key: str
    verify_token: str
    app_secret: str


@pytest.fixture()
def test_settings(tmp_path: Path) -> Settings:
    db_file = tmp_path / "test_omni_care.db"
    return Settings(
        environment="test",
        database_url=f"sqlite:///{db_file.as_posix()}",
        fernet_encryption_key=Fernet.generate_key().decode("ascii"),
        clinician_token_secret="test-clinician-token-secret-12345",
        admin_bootstrap_key="test-admin-bootstrap-key-12345",
        channel_mode="mock",
        mock_llm=True,
        eta_offline_fallback_only=True,
        enable_in_app_scheduler=False,
        rate_limit_requests_per_minute=1000,
        allow_webhook_simulation=True,
    )


@pytest.fixture()
def client(test_settings: Settings) -> Generator[TestClient, None, None]:
    mock_outbox.clear()
    app = create_app(settings=test_settings, init_db=True, start_scheduler=False)
    with TestClient(app) as test_client:
        yield test_client
    mock_outbox.clear()


def onboard_tenant(
    client: TestClient,
    *,
    admin_key: str,
    slug: str,
    name: str,
    verify_token: str = "verify-token-secret",
    app_secret: str = "meta-app-secret-12345",
    timezone: str = "America/Santiago",
) -> TenantFixture:
    res = client.post(
        "/v1/tenants",
        headers={"X-Admin-Key": admin_key},
        json={
            "slug": slug,
            "name": name,
            "industry": "healthcare",
            "whatsapp_phone_number_id": f"phone-{slug}",
            "whatsapp_access_token": f"EAAG-secret-token-{slug}",
            "whatsapp_verify_token": verify_token,
            "whatsapp_app_secret": app_secret,
            "timezone": timezone,
        },
    )
    assert res.status_code == 201, res.text
    body = res.json()
    return TenantFixture(
        id=body["tenant"]["id"],
        slug=body["tenant"]["slug"],
        name=body["tenant"]["name"],
        api_key=body["api_key"],
        verify_token=verify_token,
        app_secret=app_secret,
    )


@pytest.fixture()
def tenant_a(client: TestClient, test_settings: Settings) -> TenantFixture:
    return onboard_tenant(
        client,
        admin_key=test_settings.admin_bootstrap_key,
        slug="kine-health-spa",
        name="Kine & Health SpA",
        verify_token="kine-verify-token-1",
        app_secret="kine-app-secret-1",
    )


@pytest.fixture()
def tenant_b(client: TestClient, test_settings: Settings) -> TenantFixture:
    return onboard_tenant(
        client,
        admin_key=test_settings.admin_bootstrap_key,
        slug="muni-providencia",
        name="Programa Domiciliario Providencia",
        verify_token="muni-verify-token-2",
        app_secret="muni-app-secret-2",
    )
