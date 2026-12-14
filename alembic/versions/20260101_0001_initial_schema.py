"""Initial multi-tenant schema for omni-care-notify.

Revision ID: 20260101_0001
Revises:
Create Date: 2026-01-01 00:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260101_0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "tenants",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("slug", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("industry", sa.String(length=64), nullable=False, server_default="healthcare"),
        sa.Column("api_key_hash", sa.String(length=64), nullable=False),
        sa.Column("whatsapp_phone_number_id", sa.String(length=64), nullable=True),
        sa.Column("whatsapp_access_token_encrypted", sa.Text(), nullable=True),
        sa.Column("whatsapp_verify_token", sa.String(length=128), nullable=True),
        sa.Column("whatsapp_app_secret_encrypted", sa.Text(), nullable=True),
        sa.Column(
            "timezone", sa.String(length=64), nullable=False, server_default="America/Santiago"
        ),
        sa.Column("quiet_hours_start", sa.Integer(), nullable=False, server_default="21"),
        sa.Column("quiet_hours_end", sa.Integer(), nullable=False, server_default="8"),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_tenants_slug", "tenants", ["slug"], unique=True)
    op.create_index("ix_tenants_api_key_hash", "tenants", ["api_key_hash"], unique=True)

    op.create_table(
        "patients_contacts",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "tenant_id",
            sa.String(length=36),
            sa.ForeignKey("tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("full_name", sa.String(length=160), nullable=False),
        sa.Column("first_name", sa.String(length=80), nullable=False),
        sa.Column("phone_e164", sa.String(length=20), nullable=False),
        sa.Column("opted_out", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column(
            "preferred_channel", sa.String(length=20), nullable=False, server_default="whatsapp"
        ),
        sa.Column("telegram_chat_id", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("tenant_id", "phone_e164", name="uq_patients_contacts_tenant_phone"),
    )
    op.create_index("ix_patients_contacts_tenant_id", "patients_contacts", ["tenant_id"])
    op.create_index(
        "ix_patients_contacts_tenant_phone", "patients_contacts", ["tenant_id", "phone_e164"]
    )

    op.create_table(
        "appointments",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "tenant_id",
            sa.String(length=36),
            sa.ForeignKey("tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("external_ref", sa.String(length=128), nullable=True),
        sa.Column(
            "contact_id",
            sa.String(length=36),
            sa.ForeignKey("patients_contacts.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("professional_name", sa.String(length=160), nullable=False),
        sa.Column("modality", sa.String(length=24), nullable=False, server_default="in_clinic"),
        sa.Column("location_label", sa.String(length=255), nullable=False),
        sa.Column("dest_lat", sa.Float(), nullable=True),
        sa.Column("dest_lon", sa.Float(), nullable=True),
        sa.Column("scheduled_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="BOOKED"),
        sa.Column("eta_minutes", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "tenant_id", "external_ref", name="uq_appointments_tenant_external_ref"
        ),
    )
    op.create_index("ix_appointments_tenant_id", "appointments", ["tenant_id"])
    op.create_index("ix_appointments_contact_id", "appointments", ["contact_id"])
    op.create_index("ix_appointments_scheduled_at", "appointments", ["scheduled_at"])
    op.create_index(
        "ix_appointments_tenant_status_sched",
        "appointments",
        ["tenant_id", "status", "scheduled_at"],
    )

    op.create_table(
        "message_logs",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "tenant_id",
            sa.String(length=36),
            sa.ForeignKey("tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "appointment_id",
            sa.String(length=36),
            sa.ForeignKey("appointments.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("idempotency_key", sa.String(length=190), nullable=False),
        sa.Column("channel", sa.String(length=24), nullable=False),
        sa.Column("direction", sa.String(length=16), nullable=False),
        sa.Column("template_name", sa.String(length=120), nullable=True),
        sa.Column("provider_message_id", sa.String(length=160), nullable=True),
        sa.Column("delivery_status", sa.String(length=40), nullable=False),
        sa.Column("error_detail", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_message_logs_tenant_id", "message_logs", ["tenant_id"])
    op.create_index("ix_message_logs_appointment_id", "message_logs", ["appointment_id"])
    op.create_index(
        "ix_message_logs_idempotency_key", "message_logs", ["idempotency_key"], unique=True
    )
    op.create_index("ix_message_logs_provider_message_id", "message_logs", ["provider_message_id"])
    op.create_index(
        "ix_message_logs_tenant_created", "message_logs", ["tenant_id", "created_at"]
    )

    op.create_table(
        "human_escalations",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "tenant_id",
            sa.String(length=36),
            sa.ForeignKey("tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "appointment_id",
            sa.String(length=36),
            sa.ForeignKey("appointments.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("raw_patient_message", sa.Text(), nullable=False),
        sa.Column("parsed_intent", sa.String(length=40), nullable=False),
        sa.Column("suggested_action", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="PENDING"),
        sa.Column("resolution_note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_human_escalations_tenant_id", "human_escalations", ["tenant_id"])
    op.create_index("ix_human_escalations_appointment_id", "human_escalations", ["appointment_id"])
    op.create_index(
        "ix_human_escalations_tenant_status", "human_escalations", ["tenant_id", "status"]
    )


def downgrade() -> None:
    op.drop_table("human_escalations")
    op.drop_table("message_logs")
    op.drop_table("appointments")
    op.drop_table("patients_contacts")
    op.drop_table("tenants")
