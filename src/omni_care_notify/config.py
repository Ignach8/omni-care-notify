"""Application configuration powered by Pydantic Settings."""

from __future__ import annotations

import base64
import hashlib
from functools import lru_cache
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def _derive_dev_fernet_key(seed: str) -> str:
    digest = hashlib.sha256(seed.encode("utf-8")).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii")


class Settings(BaseSettings):
    """Typed runtime settings loaded from environment variables or `.env`."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    app_name: str = "omni-care-notify"
    environment: Literal["development", "test", "staging", "production"] = "development"
    log_level: str = "INFO"

    # Database
    database_url: str = "sqlite:///./omni_care_notify.db"

    # Security & Encryption
    fernet_encryption_key: str = Field(default="")
    clinician_token_secret: str = Field(default="dev-clinician-token-secret-change-in-prod")
    admin_bootstrap_key: str = Field(default="dev-admin-bootstrap-key-change-in-prod")

    # Messaging Channels
    channel_mode: Literal["mock", "live"] = "mock"
    meta_graph_api_version: str = "v21.0"
    whatsapp_template_language: str = "es"
    enable_fallback_channels: bool = True
    telegram_bot_token: str | None = None

    # ETA Engine
    osrm_base_url: str = "https://router.project-osrm.org"
    osrm_timeout_seconds: float = 3.5
    eta_offline_fallback_only: bool = False

    # Selective Inbound AI / LLM
    mock_llm: bool = True
    llm_provider: Literal["gemini", "openai"] = "gemini"
    gemini_api_key: str | None = None
    gemini_model: str = "gemini-2.5-flash"
    openai_api_key: str | None = None
    openai_model: str = "gpt-4o-mini"

    # Scheduler & Quiet Hours
    enable_in_app_scheduler: bool = True
    reminder_scan_interval_minutes: int = 5
    reminder_lookahead_hours: int = 24
    default_quiet_hours_start: int = 21
    default_quiet_hours_end: int = 8

    # Public endpoint protection & Demo tools
    rate_limit_requests_per_minute: int = 120
    allow_webhook_simulation: bool = True

    @model_validator(mode="after")
    def _validate_security_defaults(self) -> Settings:
        is_placeholder = (
            not self.fernet_encryption_key
            or self.fernet_encryption_key.startswith("CHANGE_ME")
        )
        if self.environment == "production":
            if is_placeholder:
                raise ValueError(
                    "FERNET_ENCRYPTION_KEY must be explicitly configured in production."
                )
            if "change-in-prod" in self.clinician_token_secret:
                raise ValueError("CLINICIAN_TOKEN_SECRET must be changed in production.")
            if "change-in-prod" in self.admin_bootstrap_key:
                raise ValueError("ADMIN_BOOTSTRAP_KEY must be changed in production.")
        elif is_placeholder:
            self.fernet_encryption_key = _derive_dev_fernet_key(
                f"{self.app_name}:{self.environment}:dev-fernet-key"
            )
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached singleton Settings instance."""
    return Settings()
