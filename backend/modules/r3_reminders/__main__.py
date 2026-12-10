"""Standalone one-shot CLI entry point for Phase 14 monthly reminder scheduling."""

from __future__ import annotations

import argparse
import json
import sys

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
    args = parser.parse_args(argv)

    if not args.sqlite_path and not args.use_env_db:
        parser.error(
            "Refusing to run without an explicit target: pass --sqlite-path <path> or --use-env-db."
        )

    cfg = get_database_config(sqlite_path=args.sqlite_path)
    alembic_ini = Path(__file__).resolve().parents[3] / "alembic.ini"
    alembic_cfg = AlembicConfig(str(alembic_ini))
    alembic_cfg.set_main_option("sqlalchemy.url", cfg.database_url)
    alembic_command.upgrade(alembic_cfg, "head")
    engine = create_db_engine(cfg)
    try:
        sf = create_session_factory(engine)
        rem_engine = MonthlyReminderEngine(sf)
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
