"""Appointment lifecycle and Home-Visit En Route dispatch API endpoints."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.orm import Session

from omni_care_notify.api.deps import (
    enforce_rate_limit,
    get_appointment_service,
    get_current_tenant,
    resolve_authorized_appointment_for_dispatch,
)
from omni_care_notify.core.phi_guard import PHIViolationError
from omni_care_notify.db.base import get_db
from omni_care_notify.db.models import Appointment, Tenant
from omni_care_notify.schemas.appointment import (
    AppointmentCreate,
    AppointmentOut,
    AppointmentStatusUpdate,
    EnRouteRequest,
    EnRouteResponse,
)
from omni_care_notify.services.appointments import AppointmentService

router = APIRouter(prefix="/v1/appointments", tags=["appointments"])


@router.post(
    "",
    response_model=AppointmentOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(enforce_rate_limit("api"))],
)
async def create_appointment(
    payload: AppointmentCreate,
    response: Response,
    db: Annotated[Session, Depends(get_db)],
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    service: Annotated[AppointmentService, Depends(get_appointment_service)],
) -> AppointmentOut:
    """Create a tenant-scoped appointment and immediately send idempotent booking notice."""
    try:
        appointment, created_new = await service.create_appointment(
            db, tenant=tenant, payload=payload
        )
    except PHIViolationError as exc:
        raise HTTPException(
            status_code=422,
            detail=str(exc),
        ) from exc

    if not created_new:
        response.status_code = status.HTTP_200_OK
    return service.to_out(appointment)


@router.get(
    "",
    response_model=list[AppointmentOut],
    dependencies=[Depends(enforce_rate_limit("api"))],
)
def list_appointments(
    db: Annotated[Session, Depends(get_db)],
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    service: Annotated[AppointmentService, Depends(get_appointment_service)],
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    modality: Annotated[str | None, Query()] = None,
) -> list[AppointmentOut]:
    """List appointments strictly belonging to the authenticated tenant."""
    appointments = service.list_appointments(
        db,
        tenant_id=tenant.id,
        status=status_filter,
        modality=modality,
    )
    return [service.to_out(appt) for appt in appointments]


@router.get(
    "/{appointment_id}",
    response_model=AppointmentOut,
    dependencies=[Depends(enforce_rate_limit("api"))],
)
def get_appointment(
    appointment_id: str,
    db: Annotated[Session, Depends(get_db)],
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    service: Annotated[AppointmentService, Depends(get_appointment_service)],
) -> AppointmentOut:
    """Retrieve a single appointment strictly scoped to the authenticated tenant."""
    appointment = service.get_appointment(
        db, tenant_id=tenant.id, appointment_id=appointment_id
    )
    if appointment is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Appointment not found.",
        )
    return service.to_out(appointment)


@router.patch(
    "/{appointment_id}/status",
    response_model=AppointmentOut,
    dependencies=[Depends(enforce_rate_limit("api"))],
)
def update_appointment_status(
    appointment_id: str,
    payload: AppointmentStatusUpdate,
    db: Annotated[Session, Depends(get_db)],
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    service: Annotated[AppointmentService, Depends(get_appointment_service)],
) -> AppointmentOut:
    """Manually update appointment status (staff override, tenant-scoped)."""
    appointment = service.get_appointment(
        db, tenant_id=tenant.id, appointment_id=appointment_id
    )
    if appointment is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Appointment not found.",
        )
    appointment.status = payload.status.value
    db.commit()
    db.refresh(appointment)
    return service.to_out(appointment)


@router.post(
    "/{appointment_id}/en-route",
    response_model=EnRouteResponse,
    dependencies=[Depends(enforce_rate_limit("en_route"))],
)
async def trigger_home_visit_en_route(
    payload: EnRouteRequest,
    db: Annotated[Session, Depends(get_db)],
    auth_context: Annotated[
        tuple[Tenant, Appointment],
        Depends(resolve_authorized_appointment_for_dispatch),
    ],
    service: Annotated[AppointmentService, Depends(get_appointment_service)],
) -> EnRouteResponse:
    """Calculate clinician road ETA (OSRM + Santiago fallback) and send idempotent En Route notice.

    Invocable by:
      1. Mobile clinician web screen using appointment-scoped `X-Clinician-Token`, or
      2. External routing app (`kine-route-santiago`) / Admin UI using tenant `X-API-Key`.
    """
    tenant, appointment = auth_context
    try:
        return await service.trigger_en_route(
            db,
            tenant=tenant,
            appointment=appointment,
            request=payload,
        )
    except PHIViolationError as exc:
        raise HTTPException(
            status_code=422,
            detail=str(exc),
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
