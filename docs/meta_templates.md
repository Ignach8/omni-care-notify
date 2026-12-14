# Meta WhatsApp Business Utility Templates (Español — Chile)

Copy and paste the exact template definitions below into **Meta Business Manager → WhatsApp Manager → Message Templates**.
All three templates are strictly **Utility** category (zero promotional text, zero clinical diagnoses / PHI) to maximize approval speed and minimize per-message cost.

---

## 1. `booking_confirmed`

- **Template Name:** `booking_confirmed`
- **Category:** `UTILITY`
- **Language:** `Spanish (es)`
- **Header:** None
- **Body:**

```text
Hola {{1}}, tu hora en {{2}} quedó agendada para el {{3}} a las {{4}} hrs con {{5}} ({{6}}). Si necesitas realizar algún cambio, responde a este mensaje.
```

- **Footer (optional):** `Mensaje automático de coordinación de agenda`
- **Example Variables (for Meta Review):**
  - `{{1}}`: `María`
  - `{{2}}`: `Kine & Health SpA`
  - `{{3}}`: `18/05/2026`
  - `{{4}}`: `09:30`
  - `{{5}}`: `Klgo. Matías Rojas`
  - `{{6}}`: `Av. Providencia 2140, Providencia`

---

## 2. `appointment_reminder_24h`

- **Template Name:** `appointment_reminder_24h`
- **Category:** `UTILITY`
- **Language:** `Spanish (es)`
- **Header:** None
- **Body:**

```text
Hola {{1}}, te recordamos tu cita para mañana {{2}} a las {{3}} hrs con {{4}} en {{5}}. Por favor confirma tu asistencia usando los botones de abajo.
```

- **Footer (optional):** `Responde STOP si no deseas recibir recordatorios`
- **Interactive Buttons (Quick Reply — 2 buttons):**
  1. **Button 1 (Index `0`):**
     - **Label:** `CONFIRMAR`
     - **Payload:** `CONFIRMAR`
  2. **Button 2 (Index `1`):**
     - **Label:** `REAGENDAR`
     - **Payload:** `REAGENDAR`
- **Example Variables (for Meta Review):**
  - `{{1}}`: `Carlos`
  - `{{2}}`: `18/05/2026`
  - `{{3}}`: `10:15`
  - `{{4}}`: `Klga. Francisca Silva`
  - `{{5}}`: `Sucursal Providencia · Box 3`

---

## 3. `home_visit_en_route`

- **Template Name:** `home_visit_en_route`
- **Category:** `UTILITY`
- **Language:** `Spanish (es)`
- **Header:** None
- **Body:**

```text
Hola {{1}}, {{2}} ya va en camino a tu domicilio. Llegará en aprox. {{3}} minutos.
```

- **Footer (optional):** `Aviso de llegada en tiempo real`
- **Example Variables (for Meta Review):**
  - `{{1}}`: `Rosa`
  - `{{2}}`: `Klgo. Matías Rojas`
  - `{{3}}`: `18`

---

## Privacy & Approval Checklist

- Never insert diagnoses, clinical procedures, medications, or patient RUT numbers into any `{{n}}` parameter (`omni-care-notify` blocks these automatically via `core/phi_guard.py`).
- Configure `WHATSAPP_TEMPLATE_LANGUAGE=es` (or `es_CL` if your WABA registers Chile-specific locale codes) in `.env`.
