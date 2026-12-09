"""Unit & API tests for Phase 9 5-language natural spoken responses and R3 TTS."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.auth.config import get_auth_config
from backend.auth.otp_provider import SimulatedDevOtpProvider
from backend.main import create_app
from backend.modules.r3_business.speech_responses import (
    SUPPORTED_SPEECH_LANGUAGES,
    build_spoken_response,
    format_spoken_amount,
)
from backend.tts_service import map_language_to_voice, prepare_tts_text


@pytest.mark.parametrize(
    ("paise", "lang", "expected_substr"),
    [
        (0, "en-IN", "zero rupees"),
        (50000, "en-IN", "five hundred rupees"),
        (125050, "en-IN", "one thousand two hundred and fifty rupees and fifty paise"),
        (10000000, "en-IN", "one lakh rupees"),
        (50000, "hi-IN", "500 रुपये"),
        (125050, "hi-IN", "1250 रुपये और 50 पैसे"),
        (50000, "te-IN", "500 రూపాయలు"),
        (50000, "ta-IN", "500 ரூபாய்"),
        (50000, "kn-IN", "500 ರೂಪಾಯಿ"),
    ],
)
def test_spoken_amount_formatting_five_languages(
    paise: int, lang: str, expected_substr: str
) -> None:
    out = format_spoken_amount(paise, lang)
    assert "₹" not in out
    assert expected_substr == out


@pytest.mark.parametrize("lang", SUPPORTED_SPEECH_LANGUAGES)
def test_build_spoken_response_all_events_no_currency_symbol(lang: str) -> None:
    events = (
        "credit_preview",
        "payment_preview",
        "credit_saved",
        "payment_saved",
        "cancelled",
        "customer_balance",
        "shop_summary",
        "transaction_history",
        "unknown_customer",
        "multiple_customers",
        "missing_amount",
        "invalid_amount",
        "overpayment",
        "ambiguous_command",
        "unsupported_command",
    )
    for ev in events:
        msg = build_spoken_response(
            ev,
            lang,
            customer_name="Ramesh",
            amount_paise=50000,
            balance_paise=80000,
            count=2,
        )
        assert msg.strip(), f"Empty response for {ev} in {lang}"
        assert "₹" not in msg, f"Currency symbol leaked into speech for {ev} in {lang}: {msg}"


def test_tts_language_validation_and_text_prep() -> None:
    assert map_language_to_voice("en-IN") == "en"
    assert map_language_to_voice("hi-IN") == "hi"
    assert map_language_to_voice("te-IN") == "te"
    assert map_language_to_voice("ta-IN") == "ta"
    assert map_language_to_voice("kn-IN") == "kn"
    with pytest.raises(ValueError):
        map_language_to_voice("en; rm -rf /")

    assert prepare_tts_text("₹500", "ta") == "500 ரூபாய்"
    assert prepare_tts_text("₹500", "kn") == "500 ರೂಪಾಯಿ"


def test_r3_tts_endpoints_require_auth_and_validate(tmp_path: Path) -> None:
    db_file = tmp_path / "r3_tts.db"
    auth_cfg = get_auth_config(
        env="test",
        auth_secret="test-auth-secret-32-chars-minimum-01",
        otp_secret="test-otp-secret-32-chars-minimum-002",
        refresh_secret="test-refresh-secret-32-chars-min-003",
        allow_simulated_otp=True,
        legacy_routes_enabled=False,
    )
    provider = SimulatedDevOtpProvider(expose_preview=False)
    app = create_app(
        db_path=str(tmp_path / "unused_legacy.db"),
        seed_demo=False,
        r3_sqlite_path=str(db_file),
        auth_config=auth_cfg,
        otp_provider=provider,
    )
    with TestClient(app) as client:
        # Unauthenticated requests must be rejected
        assert client.get("/api/r3/tts/status").status_code == 401
        assert (
            client.post("/api/r3/tts", json={"text": "Hello", "language": "en-IN"}).status_code
            == 401
        )

        # Register & get token
        r1 = client.post(
            "/api/auth/register/request-otp",
            json={
                "phone": "9876509988",
                "shop_name": "TTS Store",
                "location": "Chennai",
                "preferred_language": "ta-IN",
                "terms_accepted": True,
            },
        )
        otp = provider.get_latest_for_test("+919876509988", "REGISTER")
        v1 = client.post(
            "/api/auth/register/verify-otp",
            json={"challenge_id": r1.json()["challenge_id"], "phone": "9876509988", "otp": otp},
        )
        token = v1.json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}

        st = client.get("/api/r3/tts/status", headers=headers)
        assert st.status_code == 200
        assert "available" in st.json()

        bad_lang = client.post(
            "/api/r3/tts",
            headers=headers,
            json={"text": "Hello", "language": "fr-FR"},
        )
        assert bad_lang.status_code in (400, 503)

        # Injection-like language identifier must be rejected (400 or 422/503)
        inj_lang = client.post(
            "/api/r3/tts",
            headers=headers,
            json={"text": "Hello", "language": "te-IN; rm -rf /"},
        )
        assert inj_lang.status_code in (400, 422)

        # Overly long text (>600 chars) must be rejected by schema validation
        long_resp = client.post(
            "/api/r3/tts",
            headers=headers,
            json={"text": "a" * 601, "language": "en-IN"},
        )
        assert long_resp.status_code == 422

        # Unauthorized shop header must be rejected
        bad_shop = client.get(
            "/api/r3/tts/status",
            headers={**headers, "X-Shop-Id": "999999"},
        )
        assert bad_shop.status_code in (403, 404, 409)

        # Legacy TTS routes must remain disabled (404) when VOICEKHATA_LEGACY_ROUTES=false
        assert client.get("/api/tts/status").status_code == 404
        assert client.post("/api/tts", json={"text": "Hello", "language": "en-IN"}).status_code in (404, 405)


def test_r3_tts_busy_and_rate_limit_protection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify bounded concurrency (429 on busy) and per-user rate limiting on POST /api/r3/tts."""
    from backend import tts_service
    from backend.auth.config import AuthConfig
    from backend.auth.config import get_auth_config
    from backend.auth.otp_provider import SimulatedDevOtpProvider

    db_file = tmp_path / "r3_tts_rate.db"
    auth_cfg = get_auth_config(
        env="test",
        allow_simulated_otp=True,
        legacy_routes_enabled=False,
        auth_secret="test-auth-secret-32-chars-minimum-x",
        otp_secret="test-otp-secret-32-chars-minimum-xx",
        refresh_secret="test-refresh-secret-32-chars-min-xx",
    )
    provider = SimulatedDevOtpProvider(expose_preview=False)
    app = create_app(
        db_path=str(tmp_path / "unused_legacy.db"),
        seed_demo=False,
        r3_sqlite_path=str(db_file),
        auth_config=auth_cfg,
        otp_provider=provider,
    )
    with TestClient(app) as client:
        r1 = client.post(
            "/api/auth/register/request-otp",
            json={
                "phone": "9876509989",
                "shop_name": "TTS Rate Store",
                "location": "Bengaluru",
                "preferred_language": "kn-IN",
                "terms_accepted": True,
            },
        )
        otp = provider.get_latest_for_test("+919876509989", "REGISTER")
        v1 = client.post(
            "/api/auth/register/verify-otp",
            json={"challenge_id": r1.json()["challenge_id"], "phone": "9876509989", "otp": otp},
        )
        headers = {"Authorization": f"Bearer {v1.json()['access_token']}"}

        # Busy semaphore saturation returns HTTP 429
        def _raise_busy(_text: str, _lang: str = "en-IN"):
            raise tts_service.TtsBusyError("Speech synthesis service is busy.")

        monkeypatch.setattr("backend.modules.r3_business.router.synthesize_wav", _raise_busy)
        busy_resp = client.post(
            "/api/r3/tts",
            headers=headers,
            json={"text": "Hello", "language": "en-IN"},
        )
        assert busy_resp.status_code == 429

        # Per-user rate limit (>30 requests / 60s) returns HTTP 429
        monkeypatch.setattr(
            "backend.modules.r3_business.router.synthesize_wav",
            lambda _t, _l="en-IN": (b"RIFF\x24\x00\x00\x00WAVEfmt ", "en"),
        )
        for _ in range(29):
            ok = client.post(
                "/api/r3/tts",
                headers=headers,
                json={"text": "Hello", "language": "en-IN"},
            )
            assert ok.status_code == 200
        limited = client.post(
            "/api/r3/tts",
            headers=headers,
            json={"text": "Hello", "language": "en-IN"},
        )
        assert limited.status_code == 429


def test_five_language_18_events_and_representative_amounts() -> None:
    """Confirm all 18 events localize across 5 languages and representative paise values format cleanly."""
    from backend.modules.r3_business.speech_responses import (
        SUPPORTED_SPEECH_LANGUAGES,
        build_spoken_response,
        format_spoken_amount,
    )

    assert format_spoken_amount(0, "en-IN") == "zero rupees"
    assert format_spoken_amount(50_000, "en-IN") == "five hundred rupees"
    assert (
        format_spoken_amount(125_050, "en-IN")
        == "one thousand two hundred and fifty rupees and fifty paise"
    )
    assert format_spoken_amount(10_000_000, "en-IN") == "one lakh rupees"
    assert format_spoken_amount(50, "en-IN") == "fifty paise"

    for lang in SUPPORTED_SPEECH_LANGUAGES:
        for paise in (0, 50_000, 125_050, 10_000_000, 50):
            spoken = format_spoken_amount(paise, lang)
            assert spoken
            assert "₹" not in spoken

    events = (
        "credit_preview",
        "payment_preview",
        "credit_saved",
        "payment_saved",
        "cancelled",
        "customer_balance",
        "shop_summary",
        "transaction_history",
        "unknown_customer",
        "multiple_customers",
        "missing_amount",
        "invalid_amount",
        "overpayment",
        "ambiguous_command",
        "unsupported_command",
        "expired_confirmation",
        "duplicate_prevented",
        "network_error",
    )
    for event in events:
        for lang in SUPPORTED_SPEECH_LANGUAGES:
            msg = build_spoken_response(
                event,
                lang,
                customer_name="Ramesh",
                amount_paise=50_000,
                balance_paise=50_000,
                count=2,
            )
            assert msg and "₹" not in msg, f"Empty or currency symbol in {event}/{lang}: {msg!r}"
