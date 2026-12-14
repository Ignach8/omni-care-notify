"""Add contact_id and inbound_phone columns to human_escalations.

Revision ID: 20260102_0002
Revises: 20260101_0001
Create Date: 2026-01-02 00:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260102_0002"
down_revision: str | None = "20260101_0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("human_escalations", schema=None) as batch_op:
        batch_op.add_column(sa.Column("contact_id", sa.String(length=36), nullable=True))
        batch_op.add_column(sa.Column("inbound_phone", sa.String(length=24), nullable=True))
        batch_op.create_foreign_key(
            "fk_human_escalations_contact_id",
            "patients_contacts",
            ["contact_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch_op.create_index("ix_human_escalations_contact_id", ["contact_id"])


def downgrade() -> None:
    with op.batch_alter_table("human_escalations", schema=None) as batch_op:
        batch_op.drop_index("ix_human_escalations_contact_id")
        batch_op.drop_constraint("fk_human_escalations_contact_id", type_="foreignkey")
        batch_op.drop_column("inbound_phone")
        batch_op.drop_column("contact_id")
