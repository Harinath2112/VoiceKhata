# VoiceKhata Round 3 — Operator Runbook (Free-Tier Deployment, Migrations, Backup & Troubleshooting)

## 1. Provisional Free-First Hosting Architecture
- **Web Application + API (Same-Origin):** Docker container running `uvicorn backend.main:app` serving compiled React SPA (`frontend/dist`) and `/api/*` on `$PORT` (e.g., Render Free Web Service).
- **Database:** Managed PostgreSQL 16 (e.g., Neon Free Tier) with `sslmode=require`.
- **Zero Paid Add-Ons:** Password authentication (`VOICEKHATA_AUTH_MODE=password`), restricted owner registration (`grant_cli.py`), manual SMS (`MANUAL_SMS` via `sms:` URI + clipboard fallback), no Redis/Celery, no paid OTP/SMS/WhatsApp providers.
- **Provider Notice:** Free-tier quotas, sleep/cold-start policies, and pricing must be verified with the chosen hosting provider prior to deployment; perpetual free hosting or guaranteed uptime is not assumed.

## 2. Production Environment Variables (Exact Supported Names)
Use [.env.production.example](file:///d:/hari/Projects/VoiceKhata-main/.env.production.example) as the authoritative template:
- `VOICEKHATA_ENV=production`
- `VOICEKHATA_AUTH_MODE=password`
- `VOICEKHATA_RESTRICTED_REGISTRATION=true`
- `VOICEKHATA_ALLOW_SIMULATED_OTP=false`
- `VOICEKHATA_DEV_OTP_INBOX=false`
- `VOICEKHATA_LEGACY_ROUTES=false`
- `VOICEKHATA_SEED_DEMO=false`
- `VOICEKHATA_ENABLE_LIVE_MESSAGING=false`
- `DATABASE_URL=postgresql+psycopg://USER:PASSWORD@HOST:5432/DBNAME?sslmode=require`
- `VOICEKHATA_DB_POOL_SIZE=5` (bounded `1..20`)
- `VOICEKHATA_DB_MAX_OVERFLOW=5` (bounded `0..20`)
- `VOICEKHATA_AUTH_SECRET`, `VOICEKHATA_OTP_SECRET`, `VOICEKHATA_REFRESH_SECRET` (three distinct 32+ char random secrets)
- `VOICEKHATA_ALLOWED_ORIGINS=https://your-service.onrender.com` (explicit HTTPS origin(s); `*` is rejected)
- `PORT=10000` (injected by hosting platform)

### Direct vs Pooled PostgreSQL Connections (Neon)
- Use a **direct (unpooled)** connection string for `alembic upgrade head` (DDL/advisory locks).
- Runtime app traffic uses SQLAlchemy pooling (`VOICEKHATA_DB_POOL_SIZE=5`, `VOICEKHATA_DB_MAX_OVERFLOW=5`, `pool_pre_ping=True`), compatible with Neon pooled or direct endpoints.

## 3. Safe Database Migration Strategy (No Competing Multi-Worker Migrations)
Do **not** run `alembic upgrade head` inside the FastAPI startup lifespan for PostgreSQL.
Instead, run migrations as a single pre-deploy/release command before starting web workers:
```bash
alembic upgrade head
```
- Verified head revision: `0011_manual_sms_reminders`.
- `GET /api/ready` checks both DB connectivity (`SELECT 1`) and `alembic_version == head`, returning `503` if migrations have not been applied.

## 4. Health & Readiness Endpoints
- `GET /api/health` — Liveness probe (`200 OK`, redacted `db_path`, zero customer data).
- `GET /api/ready` — Readiness probe (`200 OK` when DB is reachable and `alembic_version` matches head; `503 Service Unavailable` otherwise, `Cache-Control: no-store`, zero credentials/paths/tracebacks).

## 5. Free-Tier Cold Start & Reminder Catch-Up
- Free-tier web services sleep after inactivity and wake on incoming HTTP requests.
- Because VoiceKhata does not rely on an external background cron daemon, opening **Reminders** and clicking **Check / Catch Up Monthly Reminders** (`POST /api/r3/reminders/manual/catchup`) evaluates the shop's current local calendar month, expires incomplete prior-month reminders (`MONTH_ROLLOVER_EXPIRED`), and creates `DUE` rows for eligible customers.

## 6. Operator Registration Grant Issuance (Restricted Onboarding)
With `VOICEKHATA_RESTRICTED_REGISTRATION=true`, new shop owners require a one-time operator-issued registration grant:
```bash
python -m backend.auth.grant_cli issue --phone +9198XXXXXXXX --ttl-minutes 60
```
Employees join an existing shop using an owner-generated invitation code/secret from **Team** without creating extra shops.

## 7. Backup & Recovery Procedures
> **Critical Financial Warning:** Restored data may be older than recent ledger transactions. Any production restore can lose transactions recorded after the backup timestamp and **requires explicit operator approval and financial reconciliation** before resuming live shop activity.

### PostgreSQL Logical Backup & Isolated Restore
1. **Backup** (credentials via `PGPASSFILE` or `PGPASSWORD` env, never hardcoded in CLI args or committed):
   ```bash
   pg_dump "$DATABASE_URL" --format=custom --no-owner --no-privileges --file="voicekhata_pg_$(date +%Y%m%d_%H%M%S).dump"
   ```
2. **Record Metadata:** Store SHA-256 checksum, UTC timestamp, and `alembic current` revision alongside encrypted off-site backup storage (retain 7 daily / 4 weekly backups).
3. **Isolated Restore Verification** (always restore into a fresh disposable database first):
   ```bash
   pg_restore --dbname="$ISOLATED_RESTORE_DATABASE_URL" --clean --if-exists --no-owner --no-privileges voicekhata_pg_backup.dump
   ```

### Local SQLite Safe Backup & Isolated Restore
Use [backup_restore_sqlite.py](file:///d:/hari/Projects/VoiceKhata-main/scripts/backup_restore_sqlite.py) (uses `sqlite3.Connection.backup()`, WAL-safe, runs `PRAGMA integrity_check`):
```powershell
.\.venv\Scripts\python.exe scripts\backup_restore_sqlite.py backup --source <path_to_db> --dest <path_to_backup>
.\.venv\Scripts\python.exe scripts\backup_restore_sqlite.py restore --backup <path_to_backup> --dest <disposable_restore_db>
```

## 8. Monitoring, Logging & Troubleshooting
- `voicekhata.ops` logs startup/shutdown (`env`, `db_dialect`, `auth_mode`), readiness failures (`database_unavailable`, `schema_mismatch`), auth rate limits, and reminder catch-up/state audit events without passwords, tokens, recovery codes, or customer PII.
- **503 on `/api/ready` (`schema_ready: false`):** Run `alembic upgrade head` against the target `DATABASE_URL`.
- **401 / Refresh issues after deploy:** Verify `VOICEKHATA_AUTH_SECRET` and `VOICEKHATA_REFRESH_SECRET` were not rotated unexpectedly and `VOICEKHATA_ALLOWED_ORIGINS` matches the exact HTTPS origin.
- **Rollback Procedure:** Redeploy the previous container image tag; if a schema downgrade is ever required, verify `alembic downgrade` safety checks first (note `0011` refuses downgrade if `MANUAL_SMS` rows exist).
