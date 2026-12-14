"""Tenant-scoped message delivery audit log routes."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from omni_care_notify.api.deps import enforce_rate_limit, get_current_tenant
from omni_care_notify.db.base import get_db
from omni_care_notify.db.models import MessageLog, Tenant
from omni_care_notify.schemas.appointment import MessageLogOut

router = APIRouter(prefix="/v1/messages", tags=["messages"])


@router.get(
    "",
    response_model=list[MessageLogOut],
    dependencies=[Depends(enforce_rate_limit("api"))],
)
def list_message_logs(
    db: Annotated[Session, Depends(get_db)],
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    appointment_id: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[MessageLogOut]:
    """List outbound and inbound notification logs scoped to the authenticated tenant."""
    stmt = (
        select(MessageLog)
        .where(MessageLog.tenant_id == tenant.id)
        .order_by(MessageLog.created_at.desc())
        .limit(limit)
    )
    if appointment_id:
        stmt = stmt.where(MessageLog.appointment_id == appointment_id)
    rows = list(db.scalars(stmt).all())
    return [MessageLogOut.model_validate(row) for row in rows]
