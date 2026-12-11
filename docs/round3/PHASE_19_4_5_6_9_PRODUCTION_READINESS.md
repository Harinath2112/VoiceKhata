# Phase 19 Batch 2 (19.4, 19.5, 19.6 & 19.9) — Production Readiness & Hardening

## 1. Batch 1 Runtime & UI Defect Closures
- **Batch 1 Manual Acceptance:** All 12 checks (`B1-01` through `B1-12`) passed by user execution on `.audit/phase19/batch1_reminders/browser/voicekhata_batch1_browser.db`.
- **Synthetic Account Fixture Repair (Recorded):** Normalized synthetic owner phone to `+919876543210` and updated password to 17-character `Merchant@12345678` hashed via configured `scrypt` (`n=32768, r=8, p=3`) in the disposable Batch 1 DB only.
- **Nullable Phone Runtime Fix (Recorded):** Fixed `get_reminder_previews()` in `backend/modules/r3_business/service.py` (`phone=c.phone or ""`) so `GET /api/r3/reminders/summary` never fails with HTTP 500 when a positive-balance customer has `phone=None`.
- **`DEF-B1-UI-001` Resolved:** Fixed `{amount}` interpolation in `frontend/src/components/r3/R3RemindersTab.tsx` across all 5 languages (`Due: ₹300` rendered once, no unresolved placeholder).
- **`DEF-B1-UI-002` Resolved:** Replaced `(Simulation Mode)` wording in `reminders.autoEnabledLabel` across `en`, `hi`, `te`, `ta`, `kn` translations with manual SMS preparation wording, and hid the incompatible WhatsApp channel toggle in `MANUAL_SMS` mode while preserving backend fields.

## 2. Manual SMS Reminder Security Hardening (`backend/modules/r3_reminders/manual_sms.py`)
- **Billing-Period Validation:** `_require_current_period()` restricts `catchup_manual_reminders` and `prepare_manual_reminder` to the shop's current calendar month (`409` otherwise), while `list_manual_reminders` retains read-only historical access. `request_manual_handoff` and `mark_manual_sent` expire stale-period `PREPARED` logs (`MONTH_ROLLOVER_EXPIRED`).
- **Stale Message & Consent Revision Protection:** `_serialize_item` and `request_manual_handoff` revalidate `planned_amount_paise == cur_bal`, `recipient_phone`, and `consent_revision` (in addition to eligibility), rejecting stale handoffs (`409`) even when `expected_balance_paise` is omitted; `R3RemindersTab.tsx` disables `Open SMS App` and `Copy Message` when `is_stale` is true.
- **Mode & Settings Enforcement:** `prepare_manual_reminder` and `request_manual_handoff` require `shop.reminder_mode == 'MANUAL_SMS'`, `auto_reminders_enabled=True`, and `reminder_sms_enabled=True` (`409` otherwise), while `mark_manual_sent` and `skip_or_cancel_manual_reminder` still allow reporting/cancelling already-initiated reminders and preserve historical `planned_amount_paise`/`reported_amount_paise`/`masked_phone`.
- **PostgreSQL Row Locking:** `_lock_customer` acquires `FOR UPDATE` on `Customer` after `AuthSession -> ShopMembership -> Shop`.

## 3. Production Configuration, Readiness & Security Headers
- **Fail-Closed Config (`backend/auth/config.py`, `backend/db/config.py`, `.env.production.example`):**
  - Production rejects wildcard `*` in `VOICEKHATA_ALLOWED_ORIGINS`, `VOICEKHATA_ENABLE_LIVE_MESSAGING=true`, `VOICEKHATA_SEED_DEMO=true` / `VOICEKHATA_DEMO_SEED=true`, SQLite fallback, simulated OTP, dev OTP inbox, legacy routes, unrestricted registration, and short/identical/dev-default secrets.
  - Added bounded `VOICEKHATA_DB_POOL_SIZE` (`1..20`) and `VOICEKHATA_DB_MAX_OVERFLOW` (`0..20`) for free-tier PostgreSQL.
- **Readiness (`GET /api/ready` in `backend/main.py`):** Read-only `SELECT 1` + `alembic_version == head` check returning `200` when ready or `503` (`Cache-Control: no-store`) with zero credentials, paths, or tracebacks.
- **Browser Security Headers:** Added `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: strict-origin-when-cross-origin`, and `Permissions-Policy: camera=(), geolocation=(), microphone=(self)`.
- **Operational Logging:** Added `voicekhata.ops` startup/shutdown and readiness-failure logging without secrets or customer PII.

## 4. Docker, Backup/Recovery & Batch 3 CI Release Gate
- **Docker (`Dockerfile`, `.dockerignore`):** Multi-stage `node:20-alpine` (`npm ci && npm run build`) + `python:3.12-slim` (`espeak-ng`, `alembic.ini`, `backend/`, `scripts/`, `frontend/dist`), non-root user `voicekhata`, dynamic `$PORT` binding `0.0.0.0`, no `--reload`, no demo seed, no embedded DB/secrets. *(Container execution deferred to Linux CI.)*
- **Backup & Recovery (`scripts/backup_restore_sqlite.py`, [OPERATOR_RUNBOOK.md](file:///d:/hari/Projects/VoiceKhata-main/docs/round3/OPERATOR_RUNBOOK.md)):** WAL-safe `sqlite3.Connection.backup()` + `PRAGMA integrity_check` verified locally; `pg_dump` / `pg_restore` documented and wired into CI.
- **Consolidated CI Gate (`.github/workflows/ci-release-gate.yml`):** Covers Linux Python 3.12 + eSpeak NG full backend suite, frontend tests + `tsc` + Vite build, PostgreSQL 16 integration + `pg_dump`/`pg_restore`, and Docker build + container smoke test.
