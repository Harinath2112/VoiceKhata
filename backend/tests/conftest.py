"""Pytest configuration for isolated Round 2 regression and Round 3 tests."""

from __future__ import annotations

import os


def pytest_configure(config) -> None:  # noqa: ARG001
    # Enable legacy Round 2 routes only for existing Round 2 regression tests
    # unless a test explicitly overrides AuthConfig(legacy_routes_enabled=False).
    os.environ.setdefault("VOICEKHATA_LEGACY_ROUTES", "true")
    os.environ.setdefault("VOICEKHATA_ALLOW_SIMULATED_OTP", "true")
