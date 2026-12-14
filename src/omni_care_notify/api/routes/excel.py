"""Excel (.xlsx) and CSV bulk import and formatted operations report export routes."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from fastapi.responses import Response
from sqlalchemy.orm import Session

from omni_care_notify.api.deps import (
    enforce_rate_limit,
    get_current_tenant,
    get_excel_bridge_service,
)
from omni_care_notify.db.base import get_db
from omni_care_notify.db.models import Tenant
from omni_care_notify.schemas.excel import ExcelImportSummary
from omni_care_notify.services.excel_bridge import ExcelBridgeService

router = APIRouter(prefix="/v1", tags=["excel-bridge"])

_MAX_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MB hard upload safety cap


@router.post(
    "/import/excel",
    response_model=ExcelImportSummary,
    dependencies=[Depends(enforce_rate_limit("excel_import"))],
)
async def import_excel(
    file: Annotated[UploadFile, File(...)],
    db: Annotated[Session, Depends(get_db)],
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    bridge: Annotated[ExcelBridgeService, Depends(get_excel_bridge_service)],
    send_booking_confirmations: Annotated[bool, Query()] = True,
) -> ExcelImportSummary:
    """Validate and bulk-import appointments from `.xlsx` or `.csv` into PostgreSQL/SQLite."""
    filename = file.filename or "agenda.xlsx"
    if not (filename.lower().endswith(".xlsx") or filename.lower().endswith(".csv")):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Unsupported file type. Please upload an '.xlsx' or '.csv' file.",
        )

    content = await file.read(_MAX_UPLOAD_BYTES + 1)
    if len(content) > _MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="Uploaded file exceeds 10 MB limit.",
        )

    try:
        return await bridge.import_file(
            db,
            tenant=tenant,
            filename=filename,
            content=content,
            send_booking_confirmations=send_booking_confirmations,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc


@router.get(
    "/export/excel",
    dependencies=[Depends(enforce_rate_limit("api"))],
)
def export_excel(
    db: Annotated[Session, Depends(get_db)],
    tenant: Annotated[Tenant, Depends(get_current_tenant)],
    bridge: Annotated[ExcelBridgeService, Depends(get_excel_bridge_service)],
) -> Response:
    """Download formatted `.xlsx` daily operations workbook scoped to the authenticated tenant."""
    workbook_bytes = bridge.export_operations_workbook(db, tenant=tenant)
    date_tag = datetime.now(UTC).astimezone(ZoneInfo(tenant.timezone)).strftime("%Y%m%d")
    filename = f"omni-care-{tenant.slug}-{date_tag}.xlsx"
    return Response(
        content=workbook_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
