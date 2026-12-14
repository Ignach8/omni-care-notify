"""Seed a local demo tenant (Kine & Health SpA) for zero-cost testing and client demos."""

from __future__ import annotations

from sqlalchemy import select

from omni_care_notify.config import get_settings
from omni_care_notify.core.security import SecretBox, generate_api_key, hash_api_key
from omni_care_notify.db.base import Base, configure_database, get_engine, get_session_factory
from omni_care_notify.db.models import Tenant


def seed_demo_tenant() -> None:
    settings = get_settings()
    configure_database(settings.database_url)
    Base.metadata.create_all(bind=get_engine())
    secret_box = SecretBox(settings.fernet_encryption_key)
    session = get_session_factory()()

    try:
        existing = session.scalar(select(Tenant).where(Tenant.slug == "kine-health-spa"))
        raw_api_key = generate_api_key(prefix="ocn_demo_")
        verify_token = "kine-health-verify-token-demo"
        app_secret = "kine-health-app-secret-demo"

        if existing is None:
            tenant = Tenant(
                slug="kine-health-spa",
                name="Kine & Health SpA",
                industry="healthcare_home_care",
                api_key_hash=hash_api_key(raw_api_key),
                whatsapp_phone_number_id="100000000000001",
                whatsapp_access_token_encrypted=secret_box.encrypt("EAAG_DEMO_ACCESS_TOKEN"),
                whatsapp_verify_token=verify_token,
                whatsapp_app_secret_encrypted=secret_box.encrypt(app_secret),
                timezone="America/Santiago",
                quiet_hours_start=21,
                quiet_hours_end=8,
                active=True,
            )
            session.add(tenant)
            session.commit()
            print("Created demo tenant 'kine-health-spa' (Kine & Health SpA).")
        else:
            existing.api_key_hash = hash_api_key(raw_api_key)
            existing.whatsapp_verify_token = verify_token
            existing.whatsapp_app_secret_encrypted = secret_box.encrypt(app_secret)
            session.commit()
            print("Rotated API key for existing demo tenant 'kine-health-spa'.")

        print(f"X-API-Key:       {raw_api_key}")
        print("Webhook URL:     http://localhost:8000/webhooks/whatsapp/kine-health-spa")
        print(f"Verify Token:    {verify_token}")
        print(f"App Secret:      {app_secret}")
        print("Admin UI:        http://localhost:8000/")
    finally:
        session.close()


if __name__ == "__main__":
    seed_demo_tenant()
