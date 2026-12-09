"""Validate JUnit XML output for the live PostgreSQL integration CI suite."""

from __future__ import annotations

import argparse
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

REQUIRED_POSTGRES_TESTS = (
    "test_postgres_connection_dialect_and_alembic_cycle",
    "test_postgres_constraints_composite_fks_and_rollback",
    "test_postgres_auth_concurrency_replay_and_legacy_migration",
    "test_postgres_r3_multi_shop_isolation_and_concurrency",
    "test_postgres_r3_team_invitations_rbac_and_revocation",
)


def validate_junit_xml(
    xml_path: Path,
    *,
    pytest_exit: int = 0,
    required_tests: tuple[str, ...] = REQUIRED_POSTGRES_TESTS,
) -> tuple[bool, str]:
    if pytest_exit != 0:
        return False, f"pytest exited with non-zero status {pytest_exit}."
    if not xml_path.exists():
        return False, f"JUnit XML report not found: {xml_path}"
    try:
        tree = ET.parse(xml_path)
    except ET.ParseError as exc:
        return False, f"Malformed JUnit XML report: {exc}"

    root = tree.getroot()
    cases = root.findall(".//testcase")
    if len(cases) < len(required_tests):
        return (
            False,
            f"Expected at least {len(required_tests)} executed tests, found {len(cases)}.",
        )

    seen_passed: set[str] = set()
    for tc in cases:
        name = tc.attrib.get("name", "")
        if tc.find("skipped") is not None:
            return False, f"Test skipped: {name}"
        if tc.find("failure") is not None:
            return False, f"Test failed: {name}"
        if tc.find("error") is not None:
            return False, f"Test errored: {name}"
        seen_passed.add(name)

    missing = [t for t in required_tests if t not in seen_passed]
    if missing:
        return False, f"Missing required PostgreSQL test(s): {', '.join(missing)}"

    return True, f"Validated {len(cases)} passed PostgreSQL integration tests (0 skipped, 0 failed)."


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate PostgreSQL JUnit XML results.")
    parser.add_argument("--xml", default="postgres-test-results.xml")
    parser.add_argument("--pytest-exit", type=int, default=0)
    args = parser.parse_args(argv)

    ok, msg = validate_junit_xml(Path(args.xml), pytest_exit=args.pytest_exit)
    print(msg)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
