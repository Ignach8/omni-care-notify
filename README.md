# omni-care-notify

**Multi-tenant clinical appointment notification, two-way Meta WhatsApp Cloud API confirmation, and home-visit ETA dispatch platform** built with **FastAPI**, **SQLAlchemy 2.0**, **Alembic**, **PostgreSQL** (with SQLite local/CI fallback), and **Pydantic v2**.

Designed for immediate clinical and municipal home-care operations in Chile (e.g., **Kine & Health SpA** and municipal home-care programs), while remaining cleanly reusable across any clinic, municipality, or field-service tenant via strict API-key isolation.

---

## Architecture Overview

```mermaid
flowchart LR
    subgraph Ops["Operations & Field Interfaces"]
        Excel["Excel / CSV Agenda<br/>(.xlsx / .csv)"]
        AdminUI["Admin Control Panel<br/>(HTML/Tailwind)"]
        ClinicianUI["Clinician Mobile View<br/>/clinician/{id}?token=..."]
        RouteApp["External Routing App<br/>(kine-route-santiago)"]
    end

    subgraph Core["omni-care-notify (FastAPI + APScheduler)"]
        API["Tenant-Scoped REST API<br/>(X-API-Key + Rate Limiter)"]
        Bridge["Excel Bridge<br/>(Import Validator + Export .xlsx)"]
        ETA["ETA Engine<br/>(OSRM + Santiago Haversine Fallback)"]
        Sched["T-24h Reminder Scheduler<br/>(Tenant TZ + Quiet Hours 21:00-08:00)"]
        Guard["PHI Guard + Idempotency<br/>(UNIQUE idempotency_key)"]
        Parser["2-Tier Inbound Parser<br/>Tier 1: Deterministic ($0)<br/>Tier 2: Selective LLM -> HITL"]
    end

    subgraph Channels["Pluggable Channel Adapters"]
        WA["Meta WhatsApp Cloud API<br/>(Graph v21.0+ Utility Templates)"]
        Mock["MockChannelAdapter<br/>(CHANNEL_MODE=mock, $0)"]
        TG["Telegram / SMS Fallbacks"]
    end

    DB[("PostgreSQL / SQLite<br/>(Fernet AES Encrypted Secrets)")]

    Excel --> Bridge --> API
    AdminUI --> API
    ClinicianUI --> API
    RouteApp --> API
    API --> ETA
    API --> Guard
    Sched --> Guard
    Guard --> Channels
    WA -- "Webhook GET/POST<br/>HMAC-SHA256 Verified" --> Parser
    Parser --> DB
    API --> DB
    Sched --> DB
```

### Core Engineering Highlights

- **Strict Multi-Tenant Isolation:** Every query is scoped to `tenant_id` derived exclusively from the SHA-256 hashed `X-API-Key`. Meta access tokens and App Secrets are encrypted at rest with **Fernet AES (`cryptography`)**.
- **PostgreSQL System of Record + Excel Bridge:** Transactional reliability with database-level `UNIQUE` idempotency (`message_logs.idempotency_key`), paired with validated `.xlsx`/`.csv` bulk import (auto-normalizing Chilean numbers like `9 1234 5678` → `+56912345678`) and formatted 3-sheet `.xlsx` daily operations export.
- **Zero-PHI Outbound Guard:** Blocks clinical diagnoses, medications, ICD-10/CIE-10 codes, and Chilean RUT numbers before any message leaves via WhatsApp templates.
- **Resilient Home-Visit ETA Dispatch:** Calls OSRM (`router.project-osrm.org`) for driving duration and falls back seamlessly to a Santiago urban Haversine + time-of-day congestion model (peak vs off-peak) if OSRM is unreachable, or accepts an explicit `override_eta_minutes`.
- **Two-Tier Inbound Parsing + Human-in-the-Loop (HITL):**
  - **Tier 1 (`$0` Deterministic):** Instant handling of `CONFIRMAR` / `REAGENDAR` Quick Reply buttons, simple Spanish affirmations/cancellations, and `STOP` / `BAJA` opt-outs.
  - **Tier 2 (Selective LLM + HITL):** Ambiguous or symptomatic Spanish messages (e.g., *"mi mamá amaneció con fiebre, ¿podemos cambiarla al jueves en la tarde?"*) produce a typed Pydantic `InboundIntent` and create a `PENDING` record in `human_escalations`—never mutating clinical schedules without staff approval.
- **Accessible Web Control Panel & Mobile Clinician View:** Lightweight HTML/Tailwind interfaces following Modern Web Guidance patterns (container-query responsive tables, accessible keyboard tabs, `:user-invalid` form validation, and touch-sized mobile targets with one-tap Google Maps / Waze links).

---

## Quick Start (Local Zero-Cost Demo)

### 1. Install dependencies

```bash
python -m venv .venv
# Windows PowerShell:
.\.venv\Scripts\Activate.ps1
# macOS / Linux:
# source .venv/bin/activate

pip install -e ".[dev]"
```

### 2. Generate sample Santiago agenda & seed a demo tenant

```bash
python scripts/generate_sample_agenda.py
python scripts/seed_demo_tenant.py
```

Copy the printed `X-API-Key` (`ocn_demo_...`).

### 3. Launch the API & Web UI

```bash
uvicorn omni_care_notify.main:app --reload
```

Open **http://localhost:8000/** in your browser:
1. Paste your `X-API-Key` and click **Conectar y cargar datos**.
2. Upload `data/sample_agenda_santiago.xlsx` under **Agenda y Excel** to import 6 Santiago clinic & home-visit appointments (automatically dispatching mock booking notices).
3. Click **Vista Clínico Móvil** on any home-visit row to open `/clinician/{appointment_id}?token=...`, tap **"Voy en camino (Calcular ETA y avisar)"**, or open Google Maps / Waze.
4. Open the **Simulador WhatsApp ($0)** tab to simulate a patient pressing `CONFIRMAR` or sending `"mi mamá amaneció con fiebre, ¿podemos cambiarla al jueves en la tarde?"` and resolve the resulting HITL escalation in the **Escalaciones HITL** tab.
5. Click **Descargar Reporte Diario (.xlsx)** to download the 3-sheet operations workbook.

---

## Running with Docker Compose (PostgreSQL + API + Dedicated Scheduler)

```bash
cp .env.example .env
# Generate a valid Fernet key and set FERNET_ENCRYPTION_KEY in .env:
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"

docker compose up --build
```

Services launched:
- `postgres`: PostgreSQL 16 with persistent volume and healthcheck.
- `api`: Runs `alembic upgrade head` automatically, then serves FastAPI on port `8000` (`ENABLE_IN_APP_SCHEDULER=false`).
- `scheduler`: Dedicated `omni-care-scheduler` worker running T-24h reminder scans while honoring each tenant's local timezone and quiet hours (`21:00–08:00`).

---

## Meta WhatsApp Business Cloud API Setup Guide

Follow these steps to switch a tenant from `CHANNEL_MODE=mock` to live production delivery:

1. **Create a Meta Developer App:**
   - Go to [Meta for Developers](https://developers.facebook.com/) → **Create App** → choose **Business** → attach your Meta Business Portfolio.
   - Add the **WhatsApp** product to the app.
2. **Provision Permanent System User Token & Credentials:**
   - In **Business Settings → System Users**, create an Admin system user, assign the WhatsApp Business Account (WABA), and generate a permanent token with `whatsapp_business_messaging` and `whatsapp_business_management` permissions.
   - Collect:
     - **Phone Number ID** (`whatsapp_phone_number_id`)
     - **Permanent Access Token** (`whatsapp_access_token`)
     - **App Secret** (`whatsapp_app_secret`, from **App Settings → Basic**)
     - A random **Verify Token** (`whatsapp_verify_token`)
3. **Submit the 3 Utility Templates:**
   - Copy and paste `booking_confirmed`, `appointment_reminder_24h`, and `home_visit_en_route` verbatim from [`docs/meta_templates.md`](docs/meta_templates.md) in **WhatsApp Manager → Message Templates**.
4. **Onboard the Tenant via API:**
   ```bash
   curl -X POST https://your-domain.cl/v1/tenants \
     -H "X-Admin-Key: $ADMIN_BOOTSTRAP_KEY" \
     -H "Content-Type: application/json" \
     -d '{
       "slug": "kine-health-spa",
       "name": "Kine & Health SpA",
       "industry": "healthcare_home_care",
       "whatsapp_phone_number_id": "<PHONE_NUMBER_ID>",
       "whatsapp_access_token": "<PERMANENT_ACCESS_TOKEN>",
       "whatsapp_verify_token": "<RANDOM_VERIFY_TOKEN>",
       "whatsapp_app_secret": "<META_APP_SECRET>",
       "timezone": "America/Santiago"
     }'
   ```
   All Meta credentials are encrypted immediately with Fernet AES before persistence.
5. **Configure the Tenant Webhook in Meta App Dashboard:**
   - **Callback URL:** `https://your-domain.cl/webhooks/whatsapp/<tenant_slug>`
   - **Verify Token:** `<RANDOM_VERIFY_TOKEN>`
   - Subscribe to the **`messages`** webhook field.
   - Meta's `GET` challenge is answered automatically and every inbound `POST` is strictly authenticated via `X-Hub-Signature-256` (HMAC-SHA256).
6. **Enable Live Mode:**
   - Set `CHANNEL_MODE=live`, `ENVIRONMENT=production`, strong `FERNET_ENCRYPTION_KEY`, `CLINICIAN_TOKEN_SECRET`, `ADMIN_BOOTSTRAP_KEY`, and `ALLOW_WEBHOOK_SIMULATION=false`.

---

## Key API Endpoints

| Method & Path | Auth | Description |
| :--- | :--- | :--- |
| `GET /health`, `GET /ready` | Public | Liveness & DB readiness probes |
| `POST /v1/tenants` | `X-Admin-Key` | Onboard an isolated tenant (returns one-time `X-API-Key`) |
| `GET /v1/tenants/me` | `X-API-Key` | Authenticated tenant metadata |
| `POST /v1/appointments` | `X-API-Key` | Create appointment + immediate idempotent booking notice |
| `GET /v1/appointments` | `X-API-Key` | List tenant appointments (`?status=`, `?modality=`) |
| `POST /v1/appointments/{id}/en-route` | `X-API-Key` or `X-Clinician-Token` | Compute OSRM/Santiago ETA & send idempotent En Route notice |
| `POST /v1/import/excel` | `X-API-Key` | Bulk-import & validate `.xlsx` / `.csv` agenda |
| `GET /v1/export/excel` | `X-API-Key` | Download formatted 3-sheet `.xlsx` daily operations report |
| `GET /v1/escalations` | `X-API-Key` | List pending/resolved HITL escalations |
| `POST /v1/escalations/{id}/resolve` | `X-API-Key` | Approve/resolve an escalation with optional status & 24h reply |
| `GET /v1/messages` | `X-API-Key` | Audit log of outbound & inbound notifications |
| `GET /webhooks/whatsapp/{tenant_slug}` | Meta Verify Token | Meta Cloud API webhook verification handshake |
| `POST /webhooks/whatsapp/{tenant_slug}` | `X-Hub-Signature-256` | Signed inbound WhatsApp messages & delivery status events |
| `GET /` | Public shell + `X-API-Key` | Operator Admin Control Panel |
| `GET /clinician/{appointment_id}?token=...` | Scoped HMAC Token | Mobile Clinician Home-Visit En Route screen |

---

## Architecture Decision Records & Docs

- [ADR 001 — PostgreSQL over Excel with `.xlsx` Bridge](docs/adr/001-postgresql-over-excel-with-xlsx-bridge.md)
- [ADR 002 — Official Meta Cloud API over Unofficial Scrapers](docs/adr/002-meta-official-cloud-api-over-unofficial-scrapers.md)
- [ADR 003 — Multi-Tenant Isolation & PHI Minimization](docs/adr/003-multi-tenant-isolation-and-phi-minimization.md)
- [Meta WhatsApp Utility Templates (Spanish — Chile)](docs/meta_templates.md)

---

## Quality & Testing

```bash
ruff check src tests scripts alembic
mypy src
pytest -v
```
