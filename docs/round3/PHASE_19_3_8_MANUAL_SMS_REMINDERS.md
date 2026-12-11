# Phase 19.3 & 19.8 — Manual SMS Monthly Reminders (`MANUAL_SMS`)

## 1. Architecture Overview
To keep VoiceKhata completely **free-first** (compatible with zero-cost hosting and no paid SMS/OTP/WhatsApp gateways), monthly balance reminders default to **`MANUAL_SMS`** mode on `Shop.reminder_mode` (`MANUAL_SMS` default; `SIMULATION` preserved for automated offline tests).

Instead of server-side SMS transmission, VoiceKhata computes monthly reminder eligibility deterministically in the backend, generates localized reminder messages, opens the merchant's native device SMS composer via an `sms:` URI (`sms:+91<10-digit>?body=...`) or clipboard copy fallback, and requires **explicit merchant confirmation** (`Mark as Sent`) before recording `USER_REPORTED_SENT`.

## 2. Migration `0011_manual_sms_reminders`
File: `backend/db/migrations/versions/0011_manual_sms_reminders.py` (extends `0010_widen_rate_limit_event_kind`).
- **`shops.reminder_mode`**: `VARCHAR(24) NOT NULL DEFAULT 'MANUAL_SMS'` with `ck_shops_reminder_mode` (`'MANUAL_SMS'`, `'SIMULATION'`).
- **`reminder_jobs` & `reminder_delivery_logs` namespaces**: `ck_reminder_jobs_namespace` and `ck_reminder_logs_namespace` widened to include `'MANUAL_SMS'`.
- **`reminder_delivery_logs` statuses**: `ck_reminder_logs_status` widened with `'DUE'`, `'PREPARED'`, `'HANDOFF_REQUESTED'`, `'USER_REPORTED_SENT'`, `'INELIGIBLE'`, `'EXPIRED'`.
- **Audit & Actor Attribution Columns on `reminder_delivery_logs`**:
  - `prepared_at`, `handoff_requested_at`, `user_reported_sent_at` (`DateTime(timezone=True)`)
  - `prepared_by_user_id`, `handoff_by_user_id`, `reported_sent_by_user_id` (named FKs `fk_reminder_logs_*` -> `users.id`)
  - `status_reason` (`String(64)`)
- **Safe Downgrade**: Refuses destructive downgrade (`RuntimeError`) if any `MANUAL_SMS` jobs or logs exist; disables/restores `PRAGMA foreign_keys` cleanly during SQLite `batch_alter_table`.

## 3. State Machine & Transitions
- **`DUE`**: Eligible customer for the shop's current billing period (`YYYY-MM`).
- **`INELIGIBLE`**: Fails eligibility (`ZERO_BALANCE`, `NO_PHONE`, `NO_CONSENT`, `ARCHIVED`).
- **`PREPARED`**: Merchant clicked **Prepare**; fresh balance, phone, consent, and shop context revalidated; localized message + `sms:` URI generated.
- **`HANDOFF_REQUESTED`**: Merchant clicked **Open SMS App** (`sms:` URI launched); does **not** claim delivery or sent status.
- **`USER_REPORTED_SENT`**: Merchant explicitly clicked **Mark as Sent** after sending from their phone.
- **`SKIPPED` / `CANCELLED`**: Merchant explicitly skipped or cancelled for the current period.
- **`EXPIRED`**: Month rolled over before completion (`EXPIRED_MONTH_ROLLOVER`).

## 4. API Endpoints (`backend/modules/r3_business/router.py`)
All routes require authenticated session, active `ShopMembership`, matching `X-Shop-Id` + `X-Shop-Context-Version`, and `credential_version` verification:
- `POST /api/r3/reminders/manual/catchup` (`PERM_REMINDER_DISPATCH`) — Evaluate/catch up `MANUAL_SMS` reminders for the current billing period.
- `GET /api/r3/reminders/manual` (`PERM_REMINDER_VIEW`) — List manual reminders with `billing_period`, `status`, and `search` filters.
- `POST /api/r3/reminders/manual/{log_id}/prepare` (`PERM_REMINDER_DISPATCH`) — Revalidate live balance/phone/consent/period and prepare localized text + `sms:` URI.
- `POST /api/r3/reminders/manual/{log_id}/handoff` (`PERM_REMINDER_DISPATCH`) — Record `HANDOFF_REQUESTED` and return fresh `sms:` URI + message.
- `POST /api/r3/reminders/manual/{log_id}/mark-sent` (`PERM_REMINDER_DISPATCH`) — Record explicit `USER_REPORTED_SENT` with actor/timestamp and audit event.
- `POST /api/r3/reminders/manual/{log_id}/skip` (`PERM_REMINDER_DISPATCH`) — Transition `DUE`/`PREPARED`/`HANDOFF_REQUESTED` to `SKIPPED`.

## 5. Catch-Up Policy & Month-Rollover Safety
`evaluate_monthly_catchup_period(..., explicit_merchant_catchup=True)` in `backend/modules/r3_reminders/scheduler.py`:
- Evaluates the shop's current local calendar month (`current_shop_period()`).
- Automatically expires incomplete prior-period `DUE` / `PREPARED` / `HANDOFF_REQUESTED` logs to `EXPIRED` (`EXPIRED_MONTH_ROLLOVER`) so stale balances from last month are never sent after rollover.
- Does not fabricate missed historical months when the shop was inactive.

## 6. Security & Concurrency Controls
- Lock order: `AuthSession -> ShopMembership -> Shop -> Customer` (`backend/modules/r3_reminders/manual_sms.py`).
- Enforces `PERM_REMINDER_VIEW` (read) and `PERM_REMINDER_DISPATCH` (owner-only mutations; employees receive `403`).
- Validates `credential_version` and `shop_context_version` against stale tokens/tabs.
- Freshly recomputes customer balance from `transactions` and rechecks `Customer.is_archived`, valid 10-digit phone, and active `CustomerConsent(channel='SMS', is_consented=True)` on `catchup`, `prepare`, `handoff`, and `mark_sent`.
- Concurrent `prepare` / `mark_sent` calls are serialized via row locks and remain idempotent without duplicating records.

## 7. Multilingual Templates & `sms:` URI Notes
- Supports all 5 languages: `en-IN`, `hi-IN`, `te-IN`, `ta-IN`, `kn-IN` (`backend/modules/r3_reminders/templates.py` + `frontend/src/i18n/translations/*.ts`).
- `build_sms_uri(phone_10, message_text)` generates `sms:+91<phone>?body=<url-encoded>`.
- **Platform Limitations & Carrier Notice**: Desktop browsers may not have a default `sms:` handler registered, and mobile OS/SMS apps enforce URL/body length limits and charge standard carrier SMS rates. VoiceKhata therefore provides a one-click **Copy Message** fallback (`copyTextToClipboard`) and clearly displays the carrier/manual-confirmation notice in the UI.

## 8. Voice Integration
`VoiceIntent.REMINDER_QUERY` in `backend/voice_parser.py` and `backend/modules/r3_business/service.py` answers `"Show pending reminders"` (and multilingual equivalents) with live manual SMS due/prepared/sent counts without generating financial confirmation tokens or mutating the ledger.

## 9. Verification Summary (Batch 1)
- **Focused Batch 1 Backend Tests (`backend/tests/test_manual_sms_reminders.py`)**: **3 passed, 0 failed** (`2.30s`).
- **Combined 13-File Backend Regression Suite**: **122 passed, 0 failed, 9 warnings** (`64.05s`, JUnit XML saved).
- **Frontend Vitest Suite**: **46 passed, 0 failed** (`20` confirmation + `26` auth/i18n/guard/API).
- **Frontend Production Build**: **PASS** (`3.09s`, `index-BW8ecWpw.js` `429.72 kB`, CSS `49.44 kB`).
- **PostgreSQL Integration Collection**: **5 tests collected** (`1.32s`). Runtime execution against live PostgreSQL 16 CI remains deferred until approved Git push/CI.
- **Protected Databases**: `data/voicekhata.db` and `.audit/manual_phase0_3/databases/voicekhata_manual_p03.db` SHA-256 hashes verified unchanged; `.audit/phase19/auth_frontend/browser/voicekhata_p19_2_browser.db` verified untouched at `0009_password_authentication`.
