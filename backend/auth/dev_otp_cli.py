"""Restricted local CLI for reading short-lived simulated OTPs during development."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from .otp_provider import prune_and_read_inbox
from .security import normalize_indian_mobile


def main(argv: list[str] | None = None) -> int:
    env = os.getenv("VOICEKHATA_ENV", "development").strip().lower()
    if env == "production":
        print("Error: Dev OTP inbox CLI is forbidden in production.", file=sys.stderr)
        return 1

    parser = argparse.ArgumentParser(description="Read latest local development OTP.")
    parser.add_argument("--phone", required=True, help="Indian mobile number")
    parser.add_argument(
        "--inbox",
        default=".audit/dev_otp_inbox.json",
        help="Path to local dev OTP inbox JSON",
    )
    args = parser.parse_args(argv)

    normalized = normalize_indian_mobile(args.phone)
    entries = prune_and_read_inbox(Path(args.inbox))
    matches = [e for e in entries if e.get("phone") == normalized]
    if not matches:
        print(f"No active dev OTP found for {normalized}.")
        return 1

    latest = matches[-1]
    print(f"Phone: {normalized} | Purpose: {latest.get('purpose')} | OTP: {latest.get('otp')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
