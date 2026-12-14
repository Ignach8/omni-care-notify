"""Validated Excel (.xlsx) and CSV bulk import + formatted daily operations export bridge."""

from __future__ import annotations

import csv
import io
import unicodedata
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from omni_care_notify.core.phi_guard import PHIViolationError
from omni_care_notify.db.models import (
    Appointment,
    HumanEscalation,
    MessageLog,
    Tenant,
)
from omni_care_notify.schemas.appointment import AppointmentCreate, PatientContactInput
from omni_care_notify.schemas.excel import (
    ExcelAppointmentRow,
    ExcelImportSummary,
    ExcelRowError,
)
from omni_care_notify.services.appointments import AppointmentService

_HEADER_ALIASES: dict[str, str] = {
    "external_ref": "external_ref",
    "referencia": "external_ref",
    "codigo": "external_ref",
    "id_cita": "external_ref",
    "ref": "external_ref",
    "full_name": "full_name",
    "nombre_completo": "full_name",
    "paciente": "full_name",
    "nombre": "full_name",
    "first_name": "first_name",
    "primer_nombre": "first_name",
    "phone": "phone_e164",
    "phone_e164": "phone_e164",
    "telefono": "phone_e164",
    "celular": "phone_e164",
    "whatsapp": "phone_e164",
    "professional_name": "professional_name",
    "profesional": "professional_name",
    "kinesiologo": "professional_name",
    "clinico": "professional_name",
    "modality": "modality",
    "modalidad": "modality",
    "tipo": "modality",
    "location_label": "location_label",
    "ubicacion": "location_label",
    "direccion": "location_label",
    "sucursal": "location_label",
    "dest_lat": "dest_lat",
    "lat": "dest_lat",
    "latitud": "dest_lat",
    "dest_lon": "dest_lon",
    "lon": "dest_lon",
    "lng": "dest_lon",
    "longitud": "dest_lon",
    "scheduled_at": "scheduled_at",
    "fecha_hora": "scheduled_at",
    "fecha": "date_part",
    "hora": "time_part",
    "preferred_channel": "preferred_channel",
    "canal": "preferred_channel",
}

_STATUS_FILLS: dict[str, str] = {
    "CONFIRMED": "D1FAE5",
    "EN_ROUTE": "DBEAFE",
    "REMINDER_SENT": "E0E7FF",
    "RESCHEDULE_REQUESTED": "FEF3C7",
    "CANCELLED": "FEE2E2",
    "COMPLETED": "E5E7EB",
    "BOOKED": "F3F4F6",
}


def _normalize_header(raw: object) -> str:
    text = str(raw or "").strip().lower()
    decomposed = unicodedata.normalize("NFKD", text)
    ascii_text = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    cleaned = ascii_text.replace(" ", "_").replace("-", "_")
    return _HEADER_ALIASES.get(cleaned, cleaned)


def _clean_optional_float(value: object) -> float | None:
    if value is None or str(value).strip() == "":
        return None
    return float(str(value).strip().replace(",", "."))


def _parse_scheduled_at(raw_row: dict[str, Any]) -> Any:
    if raw_row.get("scheduled_at") not in (None, ""):
        val = raw_row["scheduled_at"]
        if isinstance(val, datetime):
            return val
        text = str(val).strip()
        for fmt in (
            "%Y-%m-%d %H:%M:%S",
            "%Y-%m-%d %H:%M",
            "%d/%m/%Y %H:%M",
            "%d-%m-%Y %H:%M",
        ):
            try:
                return datetime.strptime(text, fmt)
            except ValueError:
                continue
        return text

    date_part = raw_row.get("date_part")
    time_part = raw_row.get("time_part")
    if date_part not in (None, "") and time_part not in (None, ""):
        combined = f"{str(date_part).strip()} {str(time_part).strip()}"
        for fmt in ("%Y-%m-%d %H:%M", "%d/%m/%Y %H:%M", "%Y-%m-%d %H:%M:%S"):
            try:
                return datetime.strptime(combined, fmt)
            except ValueError:
                continue
        return combined
    return None


def _read_tabular_rows(filename: str, content: bytes) -> list[tuple[int, dict[str, Any]]]:
    lower = filename.lower()
    rows: list[tuple[int, dict[str, Any]]] = []

    if lower.endswith(".csv"):
        try:
            decoded = content.decode("utf-8-sig")
        except UnicodeDecodeError:
            decoded = content.decode("latin-1")
        reader = csv.DictReader(io.StringIO(decoded))
        for idx, raw_dict in enumerate(reader, start=2):
            mapped = {_normalize_header(k): v for k, v in raw_dict.items() if k is not None}
            if any(str(v or "").strip() for v in mapped.values()):
                rows.append((idx, mapped))
        return rows

    if lower.endswith(".xlsx"):
        wb = load_workbook(filename=io.BytesIO(content), data_only=True, read_only=True)
        try:
            ws = wb.active
            if ws is None:
                return []
            iterator = ws.iter_rows(values_only=True)
            header_tuple = next(iterator, None)
            if not header_tuple:
                return []
            headers = [_normalize_header(h) for h in header_tuple]
            for idx, values in enumerate(iterator, start=2):
                if not any(v is not None and str(v).strip() != "" for v in values):
                    continue
                row_dict = {
                    headers[col_i]: values[col_i]
                    for col_i in range(min(len(headers), len(values)))
                    if headers[col_i]
                }
                rows.append((idx, row_dict))
        finally:
            wb.close()
        return rows

    raise ValueError("Unsupported file format. Upload an '.xlsx' or '.csv' file.")


class ExcelBridgeService:
    """Validated Excel/CSV ingestion and formatted daily operations Excel export."""

    def __init__(self, appointment_service: AppointmentService) -> None:
        self.appointment_service = appointment_service

    async def import_file(
        self,
        db: Session,
        *,
        tenant: Tenant,
        filename: str,
        content: bytes,
        send_booking_confirmations: bool = True,
    ) -> ExcelImportSummary:
        """Parse, validate, normalize, deduplicate, and persist appointments from Excel/CSV."""
        raw_rows = _read_tabular_rows(filename, content)
        imported_ids: list[str] = []
        errors: list[ExcelRowError] = []
        skipped_duplicates = 0

        for row_num, raw in raw_rows:
            ext_ref = (
                str(raw["external_ref"]).strip()
                if raw.get("external_ref") not in (None, "")
                else None
            )
            try:
                candidate = {
                    "external_ref": ext_ref,
                    "full_name": str(raw.get("full_name") or "").strip(),
                    "first_name": (
                        str(raw["first_name"]).strip()
                        if raw.get("first_name") not in (None, "")
                        else None
                    ),
                    "phone_e164": raw.get("phone_e164"),
                    "professional_name": str(raw.get("professional_name") or "").strip(),
                    "modality": raw.get("modality") or "in_clinic",
                    "location_label": str(raw.get("location_label") or "").strip(),
                    "dest_lat": _clean_optional_float(raw.get("dest_lat")),
                    "dest_lon": _clean_optional_float(raw.get("dest_lon")),
                    "scheduled_at": _parse_scheduled_at(raw),
                    "preferred_channel": str(raw.get("preferred_channel") or "whatsapp")
                    .strip()
                    .lower(),
                }
                validated = ExcelAppointmentRow.model_validate(candidate)
                localized_dt = validated.localized_scheduled_at(tenant.timezone)

                # Secondary duplicate check when external_ref is absent
                if not validated.external_ref:
                    dup = db.scalar(
                        select(Appointment)
                        .join(Appointment.contact)
                        .where(
                            Appointment.tenant_id == tenant.id,
                            Appointment.contact.has(phone_e164=validated.phone_e164),
                            Appointment.scheduled_at == localized_dt,
                            Appointment.professional_name == validated.professional_name,
                        )
                    )
                    if dup is not None:
                        skipped_duplicates += 1
                        continue

                create_payload = AppointmentCreate(
                    external_ref=validated.external_ref,
                    patient=PatientContactInput(
                        full_name=validated.full_name,
                        first_name=validated.first_name,
                        phone=validated.phone_e164,
                        preferred_channel=validated.preferred_channel,
                    ),
                    professional_name=validated.professional_name,
                    modality=validated.modality,
                    location_label=validated.location_label,
                    dest_lat=validated.dest_lat,
                    dest_lon=validated.dest_lon,
                    scheduled_at=localized_dt,
                    send_booking_confirmation=send_booking_confirmations,
                )
                appointment, created_new = await self.appointment_service.create_appointment(
                    db, tenant=tenant, payload=create_payload
                )
                if created_new:
                    imported_ids.append(appointment.id)
                else:
                    skipped_duplicates += 1
            except (ValidationError, PHIViolationError, ValueError) as exc:
                errors.append(
                    ExcelRowError(
                        row_number=row_num,
                        external_ref=ext_ref,
                        error=str(exc).splitlines()[0][:300],
                    )
                )

        return ExcelImportSummary(
            filename=filename,
            total_rows=len(raw_rows),
            imported_count=len(imported_ids),
            skipped_duplicate_count=skipped_duplicates,
            error_count=len(errors),
            created_appointment_ids=imported_ids,
            errors=errors,
        )

    def export_operations_workbook(self, db: Session, *, tenant: Tenant) -> bytes:
        """Generate a formatted `.xlsx` operations workbook scoped strictly to `tenant`."""
        wb = Workbook()
        tz = ZoneInfo(tenant.timezone)

        header_font = Font(bold=True, color="FFFFFF", size=11)
        header_fill = PatternFill(start_color="0F766E", end_color="0F766E", fill_type="solid")
        header_align = Alignment(horizontal="center", vertical="center")

        # Sheet 1: Appointments & Confirmation Statuses
        ws_appts = wb.active
        assert ws_appts is not None
        ws_appts.title = "Agenda & Estados"
        appt_headers = [
            "ID Cita",
            "Ref Externa",
            "Paciente",
            "Teléfono (E.164)",
            "Profesional",
            "Modalidad",
            "Ubicación",
            f"Fecha/Hora ({tenant.timezone})",
            "Estado",
            "ETA (min)",
            "Opt-Out",
        ]
        ws_appts.append(appt_headers)
        self._style_header_row(ws_appts, header_font, header_fill, header_align)

        appointments = list(
            db.scalars(
                select(Appointment)
                .options(joinedload(Appointment.contact))
                .where(Appointment.tenant_id == tenant.id)
                .order_by(Appointment.scheduled_at.asc())
            ).all()
        )
        for appt in appointments:
            local_str = appt.scheduled_at.astimezone(tz).strftime("%Y-%m-%d %H:%M")
            ws_appts.append(
                [
                    appt.id,
                    appt.external_ref or "",
                    appt.contact.full_name,
                    appt.contact.phone_e164,
                    appt.professional_name,
                    appt.modality,
                    appt.location_label,
                    local_str,
                    appt.status,
                    appt.eta_minutes if appt.eta_minutes is not None else "",
                    "SÍ" if appt.contact.opted_out else "NO",
                ]
            )
            status_cell = ws_appts.cell(row=ws_appts.max_row, column=9)
            fill_hex = _STATUS_FILLS.get(appt.status)
            if fill_hex:
                status_cell.fill = PatternFill(
                    start_color=fill_hex, end_color=fill_hex, fill_type="solid"
                )
        self._finalize_sheet(ws_appts)

        # Sheet 2: Human-in-the-Loop Escalations
        ws_esc = wb.create_sheet(title="Escalaciones HITL")
        esc_headers = [
            "ID Escalación",
            "ID Cita",
            "Estado",
            "Intención Detectada",
            "Mensaje Paciente",
            "Acción Sugerida",
            "Nota Resolución",
            "Creado",
        ]
        ws_esc.append(esc_headers)
        self._style_header_row(ws_esc, header_font, header_fill, header_align)

        escalations = list(
            db.scalars(
                select(HumanEscalation)
                .where(HumanEscalation.tenant_id == tenant.id)
                .order_by(HumanEscalation.created_at.desc())
            ).all()
        )
        for esc in escalations:
            ws_esc.append(
                [
                    esc.id,
                    esc.appointment_id or "",
                    esc.status,
                    esc.parsed_intent,
                    esc.raw_patient_message,
                    esc.suggested_action,
                    esc.resolution_note or "",
                    esc.created_at.astimezone(tz).strftime("%Y-%m-%d %H:%M"),
                ]
            )
        self._finalize_sheet(ws_esc)

        # Sheet 3: Message & ETA Logs
        ws_logs = wb.create_sheet(title="Logs ETA & Mensajes")
        log_headers = [
            "Timestamp",
            "ID Cita",
            "Dirección",
            "Canal",
            "Template",
            "Estado Entrega",
            "Provider ID",
            "Idempotency Key",
            "Detalle Error",
        ]
        ws_logs.append(log_headers)
        self._style_header_row(ws_logs, header_font, header_fill, header_align)

        logs = list(
            db.scalars(
                select(MessageLog)
                .where(MessageLog.tenant_id == tenant.id)
                .order_by(MessageLog.created_at.desc())
            ).all()
        )
        for log in logs:
            ws_logs.append(
                [
                    log.created_at.astimezone(tz).strftime("%Y-%m-%d %H:%M:%S"),
                    log.appointment_id or "",
                    log.direction,
                    log.channel,
                    log.template_name or "",
                    log.delivery_status,
                    log.provider_message_id or "",
                    log.idempotency_key,
                    log.error_detail or "",
                ]
            )
        self._finalize_sheet(ws_logs)

        buffer = io.BytesIO()
        wb.save(buffer)
        return buffer.getvalue()

    @staticmethod
    def _style_header_row(
        ws: Any,
        font: Font,
        fill: PatternFill,
        alignment: Alignment,
    ) -> None:
        for cell in ws[1]:
            cell.font = font
            cell.fill = fill
            cell.alignment = alignment
        ws.freeze_panes = "A2"

    @staticmethod
    def _finalize_sheet(ws: Any) -> None:
        ws.auto_filter.ref = ws.dimensions
        for col_idx, col_cells in enumerate(ws.columns, start=1):
            max_len = max((len(str(c.value or "")) for c in col_cells), default=10)
            ws.column_dimensions[get_column_letter(col_idx)].width = min(max(max_len + 3, 12), 48)
