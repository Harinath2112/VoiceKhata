"""Operator-only CLI for issuing or revoking restricted registration grants."""

from __future__ import annotations

import argparse
import sys

from backend.auth.config import get_auth_config
from backend.auth.otp_provider import UnconfiguredProductionOtpProvider
from backend.auth.service import AuthService
from backend.db.config import get_database_config
from backend.db.session import create_db_engine, create_session_factory


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Manage VoiceKhata restricted registration grants.")
    sub = parser.add_subparsers(dest="command", required=True)

    issue_p = sub.add_parser("issue", help="Issue a single-use phone-bound registration grant.")
    issue_p.add_argument("--phone", required=True, help="Target Indian mobile number")
    issue_p.add_argument("--ttl-hours", type=int, default=24, help="Grant validity in hours")
    issue_p.add_argument("--issued-by", default="operator-cli", help="Operator identifier")

    rev_p = sub.add_parser("revoke", help="Revoke active registration grants for a mobile number.")
    rev_p.add_argument("--phone", required=True, help="Target Indian mobile number")

    args = parser.parse_args(argv)
    auth_cfg = get_auth_config()
    db_cfg = get_database_config(env=auth_cfg.env)
    engine = create_db_engine(db_cfg)
    factory = create_session_factory(engine)
    svc = AuthService(
        config=auth_cfg,
        session_factory=factory,
        otp_provider=UnconfiguredProductionOtpProvider(),
    )

    if args.command == "issue":
        code, expires_at = svc.issue_registration_grant(
            phone=args.phone, ttl_hours=args.ttl_hours, issued_by=args.issued_by
        )
        print(f"GRANT_ISSUED expires_at={expires_at.isoformat()}")
        print(f"REGISTRATION_CODE={code}")
        return 0

    if args.command == "revoke":
        count = svc.revoke_registration_grants(phone=args.phone)
        print(f"GRANTS_REVOKED={count}")
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
