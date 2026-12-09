"""Validate JUnit XML output for the Phase 9 real-engine TTS CI job."""

from __future__ import annotations

import argparse
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

REQUIRED_TESTS = {
    "test_local_tts_endpoints_generate_valid_telugu_and_hindi_wav",
    "test_espeak_ng_five_language_voices_available",
    "test_r3_authenticated_tts_five_languages_real_wav",
}


def validate_junit_xml(xml_path: Path, pytest_exit: int) -> int:
    if pytest_exit != 0:
        print(f"ERROR: pytest exited with non-zero code {pytest_exit}", file=sys.stderr)
        return 1
    if not xml_path.is_file():
        print(f"ERROR: Missing JUnit XML report at {xml_path}", file=sys.stderr)
        return 1

    try:
        tree = ET.parse(xml_path)
    except ET.ParseError as exc:
        print(f"ERROR: Malformed JUnit XML report: {exc}", file=sys.stderr)
        return 1

    root = tree.getroot()
    cases = list(root.iter("testcase"))
    if len(cases) < len(REQUIRED_TESTS):
        print(
            f"ERROR: Expected at least {len(REQUIRED_TESTS)} TTS test cases, got {len(cases)}",
            file=sys.stderr,
        )
        return 1

    seen: set[str] = set()
    for case in cases:
        name = case.attrib.get("name", "")
        seen.add(name)
        if case.find("skipped") is not None:
            print(f"ERROR: Required TTS test was skipped: {name}", file=sys.stderr)
            return 1
        if case.find("failure") is not None or case.find("error") is not None:
            print(f"ERROR: TTS test failed or errored: {name}", file=sys.stderr)
            return 1

    missing = REQUIRED_TESTS - seen
    if missing:
        print(f"ERROR: Missing required TTS tests: {sorted(missing)}", file=sys.stderr)
        return 1

    print(f"OK: Validated {len(cases)} real-engine TTS tests with 0 failures and 0 skips.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--xml", required=True, type=Path)
    parser.add_argument("--pytest-exit", required=True, type=int)
    args = parser.parse_args()
    return validate_junit_xml(args.xml, args.pytest_exit)


if __name__ == "__main__":
    raise SystemExit(main())
