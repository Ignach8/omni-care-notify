"""Tests for Excel (.xlsx) and CSV import/export roundtrip, dedup, and validation."""

from __future__ import annotations

import io
from pathlib import Path

from fastapi.testclient import TestClient
from openpyxl import load_workbook

from scripts.generate_sample_agenda import generate_sample_agenda
from tests.conftest import TenantFixture


def test_xlsx_import_dedup_and_export_roundtrip(
    client: TestClient,
    tenant_a: TenantFixture,
    tmp_path: Path,
) -> None:
    xlsx_path = generate_sample_agenda(tmp_path / "sample_agenda_santiago.xlsx")
    raw_bytes = xlsx_path.read_bytes()

    # 1. Import 6 Santiago appointments
    first_import = client.post(
        "/v1/import/excel",
        headers={"X-API-Key": tenant_a.api_key},
        files={
            "file": (
                "sample_agenda_santiago.xlsx",
                raw_bytes,
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        },
    )
    assert first_import.status_code == 200, first_import.text
    summary1 = first_import.json()
    assert summary1["total_rows"] == 6
    assert summary1["imported_count"] == 6
    assert summary1["skipped_duplicate_count"] == 0
    assert summary1["error_count"] == 0

    # Verify normalized E.164 phones were persisted
    appts = client.get("/v1/appointments", headers={"X-API-Key": tenant_a.api_key}).json()
    assert len(appts) == 6
    assert all(a["contact"]["phone_e164"].startswith("+569") for a in appts)

    # 2. Re-uploading same workbook skips all duplicates safely
    second_import = client.post(
        "/v1/import/excel",
        headers={"X-API-Key": tenant_a.api_key},
        files={
            "file": (
                "sample_agenda_santiago.xlsx",
                raw_bytes,
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        },
    )
    assert second_import.status_code == 200
    summary2 = second_import.json()
    assert summary2["imported_count"] == 0
    assert summary2["skipped_duplicate_count"] == 6
    assert summary2["error_count"] == 0

    # 3. Download formatted multi-sheet Excel daily operations report
    export_res = client.get("/v1/export/excel", headers={"X-API-Key": tenant_a.api_key})
    assert export_res.status_code == 200
    assert (
        export_res.headers["content-type"]
        == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    wb = load_workbook(io.BytesIO(export_res.content))
    assert wb.sheetnames == ["Agenda & Estados", "Escalaciones HITL", "Logs ETA & Mensajes"]
    ws_agenda = wb["Agenda & Estados"]
    assert ws_agenda.max_row == 7  # 1 header + 6 rows
    ws_logs = wb["Logs ETA & Mensajes"]
    assert ws_logs.max_row == 7  # 1 header + 6 booking confirmations


def test_csv_import_reports_row_errors_and_blocks_phi(
    client: TestClient, tenant_a: TenantFixture
) -> None:
    csv_content = (
        "external_ref,paciente,telefono,profesional,modalidad,direccion,fecha_hora\n"
        "CSV-1,Laura Vega,9 8765 4321,Klgo. Matías,domicilio,Av. Suecia 1200,2026-06-20 10:00\n"
        "CSV-2,Mal Telefono,123,Klgo. Matías,clinica,Sucursal Providencia,2026-06-20 11:00\n"
        "CSV-3,Con PHI,9 8765 4322,Klgo. Matías,clinica,Control cáncer box 2,2026-06-20 12:00\n"
    ).encode()

    res = client.post(
        "/v1/import/excel",
        headers={"X-API-Key": tenant_a.api_key},
        files={"file": ("agenda.csv", csv_content, "text/csv")},
    )
    assert res.status_code == 200
    summary = res.json()
    assert summary["total_rows"] == 3
    assert summary["imported_count"] == 1
    assert summary["error_count"] == 2
    error_rows = {err["row_number"] for err in summary["errors"]}
    assert error_rows == {3, 4}
