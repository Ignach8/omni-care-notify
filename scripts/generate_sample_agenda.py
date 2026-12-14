"""Generate realistic Santiago de Chile sample agenda (`data/sample_agenda_santiago.xlsx`)."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill

ROOT_DIR = Path(__file__).resolve().parents[1]
OUTPUT_PATH = ROOT_DIR / "data" / "sample_agenda_santiago.xlsx"


def generate_sample_agenda(output_path: Path = OUTPUT_PATH) -> Path:
    """Create a realistic Santiago clinic + municipal home-visit `.xlsx` sample file."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    tz = ZoneInfo("America/Santiago")
    tomorrow = (datetime.now(tz) + timedelta(days=1)).replace(minute=0, second=0, microsecond=0)

    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "Agenda_Santiago"

    headers = [
        "external_ref",
        "full_name",
        "phone",
        "professional_name",
        "modality",
        "location_label",
        "dest_lat",
        "dest_lon",
        "scheduled_at",
        "preferred_channel",
    ]
    ws.append(headers)

    header_fill = PatternFill(start_color="0F766E", end_color="0F766E", fill_type="solid")
    header_font = Font(bold=True, color="FFFFFF")
    for cell in ws[1]:
        cell.fill = header_fill
        cell.font = header_font

    sample_rows = [
        [
            "KH-2026-001",
            "María González Paredes",
            "9 8123 4567",
            "Klgo. Matías Rojas",
            "home_visit",
            "Av. Providencia 2140, Depto 402, Providencia",
            -33.4215,
            -70.6105,
            tomorrow.replace(hour=9, minute=30).strftime("%Y-%m-%d %H:%M"),
            "whatsapp",
        ],
        [
            "KH-2026-002",
            "Carlos Muñoz Valdivia",
            "+56 9 7654-3210",
            "Klga. Francisca Silva",
            "in_clinic",
            "Sucursal Providencia · Box 3",
            -33.4263,
            -70.6168,
            tomorrow.replace(hour=10, minute=15).strftime("%Y-%m-%d %H:%M"),
            "whatsapp",
        ],
        [
            "KH-2026-003",
            "Rosa Contreras Fuentes",
            "09 6543 2109",
            "Klgo. Matías Rojas",
            "home_visit",
            "Av. Irarrázaval 3450, Ñuñoa",
            -33.4547,
            -70.5948,
            tomorrow.replace(hour=11, minute=0).strftime("%Y-%m-%d %H:%M"),
            "whatsapp",
        ],
        [
            "KH-2026-004",
            "Jorge Herrera Lagos",
            "56954321098",
            "TENS Camila Soto",
            "home_visit",
            "Av. Apoquindo 4800, Las Condes",
            -33.4126,
            -70.5782,
            tomorrow.replace(hour=12, minute=30).strftime("%Y-%m-%d %H:%M"),
            "whatsapp",
        ],
        [
            "KH-2026-005",
            "Elena Morales Díaz",
            "9 4321 0987",
            "Klga. Francisca Silva",
            "in_clinic",
            "Sucursal Providencia · Box 1",
            -33.4263,
            -70.6168,
            tomorrow.replace(hour=15, minute=0).strftime("%Y-%m-%d %H:%M"),
            "whatsapp",
        ],
        [
            "KH-2026-006",
            "Pedro Araya Bravo",
            "+56932109876",
            "Klgo. Matías Rojas",
            "home_visit",
            "Av. Pajaritos 3120, Maipú",
            -33.4946,
            -70.7556,
            tomorrow.replace(hour=16, minute=30).strftime("%Y-%m-%d %H:%M"),
            "whatsapp",
        ],
    ]

    for row in sample_rows:
        ws.append(row)

    wb.save(output_path)
    return output_path


if __name__ == "__main__":
    generated = generate_sample_agenda()
    print(f"Generated sample Santiago agenda workbook at: {generated}")
