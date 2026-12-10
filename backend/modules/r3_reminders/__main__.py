"""Standalone one-shot CLI entry point for Phase 14 monthly reminder scheduling."""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig

from backend.db.config import get_database_config
from backend.db.session import create_db_engine, create_session_factory

from .engine import MonthlyReminderEngine


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="VoiceKhata Phase 14 monthly reminder scheduler tick (simulation mode only)."
    )
    parser.add_argument("--sqlite-path", default=None, help="Explicit isolated SQLite DB path.")
    parser.add_argument(
        "--use-env-db",
        action="store_true",
        help="Explicitly target VOICEKHATA_DATABASE_URL / DATABASE_URL (e.g., PostgreSQL).",
    )
    parser.add_argument("--batch-limit", type=int, default=50, help="Max due logs to process.")
    parser.add_argument("--catchup-hours", type=int, default=48, help="Catch-up window in hours.")
    parser.add_argument(
        "--now-utc",
        default=None,
        help="Optional ISO-8601 UTC timestamp for deterministic dev/test verification (requires --sqlite-path or --allow-test-clock).",
    )
    parser.add_argument(
        "--allow-test-clock",
        action="store_true",
        help="Explicitly allow --now-utc when targeting --use-env-db in automated tests.",
    )
    args = parser.parse_args(argv)

    if not args.sqlite_path and not args.use_env_db:
        parser.error(
            "Refusing to run without an explicit target: pass --sqlite-path <path> or --use-env-db."
        )
    env_name = (os.getenv("VOICEKHATA_ENV") or os.getenv("ENV") or "").strip().lower()
    if args.now_utc:
        if env_name not in ("development", "dev", "test", "local"):
            parser.error(
                "--now-utc requires VOICEKHATA_ENV/ENV to be explicitly set to development, dev, test, or local."
            )
        if not args.allow_test_clock:
            parser.error("--now-utc requires explicit --allow-test-clock.")
        if not args.sqlite_path or args.use_env_db:
            parser.error("--now-utc requires an explicit isolated --sqlite-path and cannot be used with --use-env-db.")

    now_fn = None
    if args.now_utc:
        raw_ts = args.now_utc.strip()
        if raw_ts.endswith("Z"):
            raw_ts = raw_ts[:-1] + "+00:00"
        try:
            parsed_dt = datetime.fromisoformat(raw_ts)
        except ValueError as exc:
            parser.error(f"Malformed --now-utc timestamp: {exc}")
        if parsed_dt.tzinfo is None:
            parser.error("--now-utc must be timezone-aware (e.g. 2026-10-01T03:45:00Z).")
        parsed_dt = parsed_dt.astimezone(timezone.utc)
        now_fn = lambda: parsed_dt

    cfg = get_database_config(sqlite_path=args.sqlite_path)
    alembic_ini = Path(__file__).resolve().parents[3] / "alembic.ini"
    alembic_cfg = AlembicConfig(str(alembic_ini))
    alembic_cfg.set_main_option("sqlalchemy.url", cfg.database_url)
    alembic_command.upgrade(alembic_cfg, "head")
    engine = create_db_engine(cfg)
    try:
        sf = create_session_factory(engine)
        rem_engine = MonthlyReminderEngine(sf, now_fn=now_fn) if now_fn else MonthlyReminderEngine(sf)
        summary = rem_engine.run_scheduler_tick(
            batch_limit=max(1, min(200, args.batch_limit)),
            catchup_hours=max(1, min(168, args.catchup_hours)),
        )
        print(json.dumps(summary.__dict__, sort_keys=True))
        return 0
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
