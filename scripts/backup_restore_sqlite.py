"""Safe SQLite online backup and isolated restore utility for operator verification."""

from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path


def backup_sqlite(source: Path, dest: Path) -> tuple[str, str]:
    """Create a consistent WAL-safe SQLite backup using sqlite3.Connection.backup()."""
    if not source.is_file():
        raise FileNotFoundError(f"Source SQLite database does not exist: {source}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        raise FileExistsError(f"Destination backup already exists: {dest}")

    src_conn = sqlite3.connect(f"file:{source}?mode=ro", uri=True)
    dst_conn = sqlite3.connect(str(dest))
    try:
        src_conn.backup(dst_conn)
        dst_conn.commit()
        integrity = dst_conn.execute("PRAGMA integrity_check").fetchone()[0]
        rev_row = dst_conn.execute("SELECT version_num FROM alembic_version").fetchone()
        rev = str(rev_row[0]) if rev_row else "unknown"
        if integrity != "ok":
            raise RuntimeError(f"Backup integrity check failed: {integrity}")
        return integrity, rev
    finally:
        dst_conn.close()
        src_conn.close()


def restore_sqlite(backup: Path, dest: Path) -> tuple[str, str]:
    """Restore a verified SQLite backup into an isolated destination (never overwriting live DBs)."""
    if not backup.is_file():
        raise FileNotFoundError(f"Backup file does not exist: {backup}")
    if dest.name == "voicekhata.db":
        raise ValueError("Refusing to restore into protected legacy database filename 'voicekhata.db'.")
    if dest.exists():
        raise FileExistsError(f"Refusing to overwrite existing target database: {dest}")

    dest.parent.mkdir(parents=True, exist_ok=True)
    bkp_conn = sqlite3.connect(f"file:{backup}?mode=ro", uri=True)
    try:
        bkp_integ = bkp_conn.execute("PRAGMA integrity_check").fetchone()[0]
        if bkp_integ != "ok":
            raise RuntimeError(f"Source backup failed integrity_check: {bkp_integ}")
    finally:
        bkp_conn.close()

    return backup_sqlite(backup, dest)


def main() -> int:
    parser = argparse.ArgumentParser(description="VoiceKhata safe SQLite backup/restore CLI.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_bkp = sub.add_parser("backup", help="Create a consistent SQLite backup.")
    p_bkp.add_argument("--source", required=True, type=Path)
    p_bkp.add_argument("--dest", required=True, type=Path)

    p_rst = sub.add_parser("restore", help="Restore a SQLite backup to an isolated path.")
    p_rst.add_argument("--backup", required=True, type=Path)
    p_rst.add_argument("--dest", required=True, type=Path)

    args = parser.parse_args()
    if args.cmd == "backup":
        integ, rev = backup_sqlite(args.source.resolve(), args.dest.resolve())
        print(f"BACKUP_OK integrity={integ} alembic_version={rev} dest={args.dest}")
        return 0
    integ, rev = restore_sqlite(args.backup.resolve(), args.dest.resolve())
    print(f"RESTORE_OK integrity={integ} alembic_version={rev} dest={args.dest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
