"""Server-rendered Admin Control Panel and Mobile Clinician Home-Visit views."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated
from urllib.parse import quote_plus
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Query, Request, status
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from omni_care_notify.api.deps import enforce_rate_limit, get_app_settings
from omni_care_notify.config import Settings
from omni_care_notify.core.security import verify_clinician_token
from omni_care_notify.db.base import get_db
from omni_care_notify.db.models import Appointment

_TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
templates = Jinja2Templates(directory=str(_TEMPLATES_DIR))

router = APIRouter(tags=["web-ui"], include_in_schema=False)


@router.get("/", response_class=HTMLResponse)
def admin_dashboard(
    request: Request,
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> HTMLResponse:
    """Render the responsive Operator / Clinic Admin Control Panel."""
    return templates.TemplateResponse(
        request=request,
        name="admin.html",
        context={
            "app_name": settings.app_name,
            "channel_mode": settings.channel_mode,
            "mock_llm": settings.mock_llm,
            "allow_simulation": settings.allow_webhook_simulation,
        },
    )


@router.get(
    "/clinician/{appointment_id}",
    response_class=HTMLResponse,
    dependencies=[Depends(enforce_rate_limit("clinician_ui"))],
)
def clinician_mobile_view(
    appointment_id: str,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_app_settings)],
    token: Annotated[str | None, Query()] = None,
) -> HTMLResponse:
    """Render the mobile-first Clinician Home-Visit En Route screen.

    Requires a valid appointment-scoped HMAC `token` query parameter so no patient
    or cross-tenant appointment details are ever exposed to unauthenticated requests.
    """
    appointment = db.scalar(
        select(Appointment)
        .options(joinedload(Appointment.contact), joinedload(Appointment.tenant))
        .where(Appointment.id == appointment_id)
    )

    is_authorized = (
        appointment is not None
        and appointment.tenant is not None
        and appointment.tenant.active
        and verify_clinician_token(
            token=token,
            tenant_id=appointment.tenant_id,
            appointment_id=appointment.id,
            secret=settings.clinician_token_secret,
        )
    )

    if not is_authorized or appointment is None:
        return templates.TemplateResponse(
            request=request,
            name="clinician.html",
            status_code=status.HTTP_401_UNAUTHORIZED,
            context={
                "authorized": False,
                "appointment": None,
                "clinician_token": "",
                "local_datetime": "",
                "google_maps_url": "#",
                "waze_url": "#",
            },
        )

    tz = ZoneInfo(appointment.tenant.timezone)
    local_dt = appointment.scheduled_at.astimezone(tz).strftime("%d/%m/%Y %H:%M")

    if appointment.dest_lat is not None and appointment.dest_lon is not None:
        coords = f"{appointment.dest_lat},{appointment.dest_lon}"
        google_maps_url = (
            f"https://www.google.com/maps/dir/?api=1&destination={coords}&travelmode=driving"
        )
        waze_url = f"https://waze.com/ul?ll={coords}&navigate=yes"
    else:
        encoded_addr = quote_plus(f"{appointment.location_label}, Chile")
        google_maps_url = (
            f"https://www.google.com/maps/dir/?api=1&destination={encoded_addr}&travelmode=driving"
        )
        waze_url = f"https://waze.com/ul?q={encoded_addr}&navigate=yes"

    return templates.TemplateResponse(
        request=request,
        name="clinician.html",
        context={
            "authorized": True,
            "appointment": appointment,
            "tenant_name": appointment.tenant.name,
            "tenant_timezone": appointment.tenant.timezone,
            "clinician_token": token or "",
            "local_datetime": local_dt,
            "google_maps_url": google_maps_url,
            "waze_url": waze_url,
        },
    )
