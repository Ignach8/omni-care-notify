# ADR 002: Official Meta WhatsApp Cloud API over Unofficial Scrapers / Web Automation

- **Status:** Accepted
- **Date:** 2026-01-15
- **Context:** Many small clinical notification scripts rely on unofficial WhatsApp Web automation (`whatsapp-web.js`, Baileys, Selenium/Playwright browser sessions) to avoid template approval or Meta Business verification.

## Decision

`omni-care-notify` integrates exclusively with the **official Meta WhatsApp Cloud API (`Graph API v21.0+`)** via a pluggable `NotificationChannel` interface, paired with a zero-cost `MockChannelAdapter` (`CHANNEL_MODE=mock`) for local development and CI, plus pluggable fallback adapters (`TelegramFallbackAdapter`, `SmsStubAdapter`).

### Why Official Cloud API Wins for Healthcare & Municipal Operations
1. **Zero Ban Risk & SLA Stability:** Unofficial WhatsApp Web scrapers violate Meta Terms of Service and routinely trigger sudden number bans—unacceptable when elderly home-care patients rely on clinical arrival notices.
2. **Approved Utility Templates & Interactive Quick Replies:** Official Utility templates (`booking_confirmed`, `appointment_reminder_24h`, `home_visit_en_route`) deliver native `CONFIRMAR` / `REAGENDAR` Quick Reply buttons that drive deterministic `$0` inbound parsing.
3. **Cryptographic Webhook Authenticity:** Meta signs every inbound `POST` payload with `X-Hub-Signature-256` (HMAC-SHA256 using the tenant's App Secret), allowing strict tamper rejection before JSON parsing.
4. **24-Hour Customer Service Window:** Patient-initiated replies open a 24-hour free-form service window for automated acknowledgements and human-in-the-loop staff follow-ups at predictable Utility/Service pricing.

## Consequences

- **Positive:** Enterprise-grade deliverability, cryptographically authenticated two-way webhooks, transparent per-conversation cost structure, and multi-tenant onboarding without running fragile headless Chrome containers per clinic.
- **Negative:** Each onboarded tenant must complete Meta Business verification and submit the three Utility templates (documented copy-paste-ready in `docs/meta_templates.md`).
