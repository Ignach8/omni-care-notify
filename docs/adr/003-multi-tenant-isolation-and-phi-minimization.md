# ADR 003: Strict Multi-Tenant Data Isolation and PHI Minimization

- **Status:** Accepted
- **Date:** 2026-01-15
- **Context:** `omni-care-notify` serves multiple independent clinics, municipal home-care programs, and field-service organizations on shared infrastructure, handling sensitive healthcare logistics under Chilean Ley 19.628 / Ley 20.584 (patient rights & data privacy) and HIPAA-aligned best practices.

## Decision

We enforce **defense-in-depth multi-tenant isolation** and **strict outbound PHI minimization** at every layer:

1. **Cryptographic Credential Protection at Rest:** Each tenant's `whatsapp_access_token` and `whatsapp_app_secret` are encrypted at rest with **Fernet (AES-128-CBC + HMAC-SHA256)** via `SecretBox`. Tenant API keys are stored strictly as SHA-256 hashes (`api_key_hash`); plaintext keys are returned once at onboarding.
2. **Server-Derived Tenant Scoping:** Every `/v1/*` API route resolves `Tenant` exclusively from the `X-API-Key` header and filters all SQLAlchemy queries by `tenant_id == tenant.id`. Cross-tenant resource probes return `404 Not Found` to prevent ID enumeration.
3. **Scoped Clinician Mobile Links:** Mobile home-visit screens (`/clinician/{appointment_id}?token=...`) verify an HMAC-SHA256 token bound strictly to `(tenant_id, appointment_id)`, ensuring a clinician can only view and dispatch ETA for that single assigned visit without ever possessing the tenant's master API key.
4. **Zero-PHI Outbound Guard (`core/phi_guard.py`):** Every outbound WhatsApp template parameter and service-window reply is inspected before dispatch. Clinical diagnoses, sensitive conditions, medications, ICD-10/CIE-10 codes, and Chilean national IDs (RUT) raise `PHIViolationError`, halting transmission and logging `BLOCKED_PHI` without persisting the offending raw clinical text in error details.
5. **Human-in-the-Loop (HITL) Safety Boundary:** Ambiguous or symptomatic inbound Spanish replies (e.g., fever, acute pain, rescheduling requests) are classified by the Tier-2 selective LLM into a typed `InboundIntent` and routed to `human_escalations` (`PENDING`)—never automatically modifying clinical schedules without staff approval.

## Consequences

- **Positive:** Strong regulatory posture for both private clinics and Chilean municipalities; dramatically reduced blast radius if a single tenant key or clinician link is misplaced.
- **Negative:** Outbound template fields must remain strictly logistical (first name, date/time, clinician name, location/ETA); any detailed clinical conversation must occur directly with clinical staff outside automated templates.
