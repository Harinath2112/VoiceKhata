"""Synthetic JUnit XML validation tests for PostgreSQL CI gate."""

from __future__ import annotations

from pathlib import Path

from backend.tests.validate_postgres_junit import REQUIRED_POSTGRES_TESTS, main, validate_junit_xml


def _make_xml(cases_xml: str) -> str:
    return f'<?xml version="1.0" encoding="utf-8"?><testsuites><testsuite name="pytest">{cases_xml}</testsuite></testsuites>'


def test_junit_validator_accepts_all_five_passed(tmp_path: Path) -> None:
    cases = "".join(f'<testcase name="{name}" time="0.2"/>' for name in REQUIRED_POSTGRES_TESTS)
    xml_file = tmp_path / "ok.xml"
    xml_file.write_text(_make_xml(cases), encoding="utf-8")

    ok, msg = validate_junit_xml(xml_file, pytest_exit=0)
    assert ok is True
    assert "5 passed" in msg
    assert main(["--xml", str(xml_file), "--pytest-exit", "0"]) == 0


def test_junit_validator_rejects_failed_skipped_missing_and_malformed(tmp_path: Path) -> None:
    # Missing file
    ok, _ = validate_junit_xml(tmp_path / "does_not_exist.xml", pytest_exit=0)
    assert ok is False

    # Non-zero pytest exit code
    cases = "".join(f'<testcase name="{name}"/>' for name in REQUIRED_POSTGRES_TESTS)
    ok_xml = tmp_path / "nonzero.xml"
    ok_xml.write_text(_make_xml(cases), encoding="utf-8")
    ok, _ = validate_junit_xml(ok_xml, pytest_exit=1)
    assert ok is False

    # Malformed XML
    bad_xml = tmp_path / "bad.xml"
    bad_xml.write_text("<testsuite><testcase", encoding="utf-8")
    ok, _ = validate_junit_xml(bad_xml, pytest_exit=0)
    assert ok is False

    # Skipped test
    skipped_cases = "".join(
        f'<testcase name="{name}">{"<skipped/>" if i == 0 else ""}</testcase>'
        for i, name in enumerate(REQUIRED_POSTGRES_TESTS)
    )
    skip_xml = tmp_path / "skip.xml"
    skip_xml.write_text(_make_xml(skipped_cases), encoding="utf-8")
    ok, msg = validate_junit_xml(skip_xml, pytest_exit=0)
    assert ok is False and "skipped" in msg.lower()
    assert main(["--xml", str(skip_xml), "--pytest-exit", "0"]) == 1

    # Failed test
    failed_cases = "".join(
        f'<testcase name="{name}">{"<failure message=\"boom\"/>" if i == 1 else ""}</testcase>'
        for i, name in enumerate(REQUIRED_POSTGRES_TESTS)
    )
    fail_xml = tmp_path / "fail.xml"
    fail_xml.write_text(_make_xml(failed_cases), encoding="utf-8")
    ok, msg = validate_junit_xml(fail_xml, pytest_exit=0)
    assert ok is False and "failed" in msg.lower()

    # Missing required test (only 4 present)
    four_cases = "".join(f'<testcase name="{name}"/>' for name in REQUIRED_POSTGRES_TESTS[:4])
    four_xml = tmp_path / "four.xml"
    four_xml.write_text(_make_xml(four_cases), encoding="utf-8")
    ok, _ = validate_junit_xml(four_xml, pytest_exit=0)
    assert ok is False
