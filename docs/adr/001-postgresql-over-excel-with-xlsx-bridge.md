# ADR 001: PostgreSQL as Strict System of Record with Validated `.xlsx` Operations Bridge

- **Status:** Accepted
- **Date:** 2026-01-15
- **Context:** Clinics (such as Kine & Health SpA) and Chilean municipal home-care programs overwhelmingly manage daily schedules in Excel spreadsheets, yet automated two-way WhatsApp reminders, idempotency guarantees, and concurrent clinician ETA dispatches require transactional integrity.

## Decision

We adopt **PostgreSQL** (via SQLAlchemy 2.0 + Alembic migrations, with SQLite parity for zero-dependency local/CI testing) as the **sole authoritative system of record**, while exposing a dedicated **Excel/CSV Bridge** (`POST /v1/import/excel` and `GET /v1/export/excel`) for operational interoperability.

### Key Invariants
1. **No Spreadsheet-as-Database Anti-Pattern:** Webhooks, T-24h scheduler scans, and clinician ETA dispatches never read or mutate `.xlsx` files directly.
2. **Idempotent Transactional Ledger:** `message_logs.idempotency_key` carries a database-level `UNIQUE` constraint, eliminating duplicate WhatsApp sends across retries and horizontal worker restarts.
3. **Validated Bulk Ingestion:** Uploaded `.xlsx` and `.csv` schedules pass row-by-row through Pydantic v2 validation, Chilean E.164 phone normalization (`9 1234 5678` -> `+56912345678`), PHI minimization checks, and duplicate skipping, returning actionable per-row error diagnostics without aborting valid rows.
4. **Daily Ops Reporting Export:** Staff can download a formatted multi-sheet `.xlsx` operations workbook (`Agenda & Estados`, `Escalaciones HITL`, `Logs ETA & Mensajes`) at any moment.

## Consequences

- **Positive:** Zero race conditions, ACID-backed audit trails, instant tenant isolation via indexed `tenant_id` foreign keys, and zero friction for clinical coordinators accustomed to Excel.
- **Negative:** Requires database migrations (managed cleanly via Alembic) and periodic schedule synchronization when external EHR/municipal tools lack live webhook push.
