"""Real eSpeak NG 5-language TTS integration tests for Linux CI."""

from __future__ import annotations

import io
import os
import subprocess
import wave
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.auth.config import get_auth_config
from backend.auth.otp_provider import SimulatedDevOtpProvider
from backend.main import create_app
from backend.tts_service import resolve_espeak_installation


def _require_live_tts_ci() -> None:
    if os.getenv("VOICEKHATA_RUN_TTS_TESTS") != "1":
        pytest.skip("Set VOICEKHATA_RUN_TTS_TESTS=1 to run live eSpeak NG integration tests.")


def _setup_r3_owner_headers(
    client: TestClient, provider: SimulatedDevOtpProvider, phone: str
) -> dict[str, str]:
    req_otp = client.post(
        "/api/auth/register/request-otp",
        json={
            "phone": phone,
            "shop_name": "TTS CI Kirana",
            "location": "Hyderabad",
            "preferred_language": "en-IN",
            "terms_accepted": True,
        },
    )
    assert req_otp.status_code == 200, req_otp.text
    otp = provider.get_latest_for_test(f"+91{phone}", "REGISTER")
    assert otp is not None
    verify = client.post(
        "/api/auth/register/verify-otp",
        json={
            "challenge_id": req_otp.json()["challenge_id"],
            "phone": phone,
            "otp": otp,
        },
    )
    assert verify.status_code in (200, 201), verify.text
    body = verify.json()
    return {
        "Authorization": f"Bearer {body['access_token']}",
        "X-Shop-Id": str(body["active_shop_id"]),
        "X-Shop-Context-Version": str(body["shop_context_version"]),
    }


@pytest.mark.tts
def test_espeak_ng_five_language_voices_available() -> None:
    """Verify eSpeak NG binary and en/hi/te/ta/kn voices are installed in CI."""
    _require_live_tts_ci()
    installation = resolve_espeak_installation()
    assert installation is not None, "eSpeak NG executable must be installed when VOICEKHATA_RUN_TTS_TESTS=1"

    proc = subprocess.run(
        [installation.executable, "--voices"],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert proc.returncode == 0, f"espeak-ng --voices failed: {proc.stderr}"
    voice_lines = proc.stdout.lower()
    for code in ("en", "hi", "te", "ta", "kn"):
        assert f" {code} " in voice_lines or f"\t{code}\t" in voice_lines or f"/{code}" in voice_lines or f" {code}\n" in voice_lines, (
            f"Expected eSpeak NG voice '{code}' to be available in:\n{proc.stdout}"
        )


@pytest.mark.tts
def test_r3_authenticated_tts_five_languages_real_wav(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify authenticated /api/r3/tts/status and /api/r3/tts synthesize real WAVs in all 5 languages."""
    _require_live_tts_ci()
    db_file = tmp_path / "r3_tts_ci.db"
    monkeypatch.setenv("VOICEKHATA_ENV", "test")
    monkeypatch.setenv("TMPDIR", str(tmp_path / "tts_tmp"))
    (tmp_path / "tts_tmp").mkdir(parents=True, exist_ok=True)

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
        headers = _setup_r3_owner_headers(client, provider, "9876500199")

        status_resp = client.get("/api/r3/tts/status", headers=headers)
        assert status_resp.status_code == 200
        status_body = status_resp.json()
        assert status_body["available"] is True
        assert status_body["engine"] == "espeak-ng"
        for v in ("en", "hi", "te", "ta", "kn"):
            assert v in status_body["voices"]

        samples = [
            ("en-IN", "en", "Record 500 rupees credit for Ramesh."),
            ("hi-IN", "hi", "रमेश के खाते में 500 रुपये उधार दर्ज करें।"),
            ("te-IN", "te", "రమేష్ ఖాతాలో 500 రూపాయలు బాకీ నమోదు చేయండి."),
            ("ta-IN", "ta", "ரமேஷ் கணக்கில் 500 ரூபாய் கடன் பதிவு செய்யவா?"),
            ("kn-IN", "kn", "ರಮೇಶ್ ಖಾತೆಯಲ್ಲಿ 500 ರೂಪಾಯಿ ಬಾಕಿ ದಾಖಲಿಸಲೇ?"),
        ]
        for lang, expected_voice, text in samples:
            resp = client.post("/api/r3/tts", headers=headers, json={"text": text, "language": lang})
            assert resp.status_code == 200, f"{lang} failed: {resp.status_code} {resp.text}"
            assert resp.headers["content-type"].startswith("audio/wav")
            assert resp.headers.get("cache-control") == "no-store"
            assert resp.headers.get("x-voicekhata-tts-voice") == expected_voice
            assert resp.content[:4] == b"RIFF"
            assert resp.content[8:12] == b"WAVE"
            with wave.open(io.BytesIO(resp.content), "rb") as wav_file:
                channels = wav_file.getnchannels()
                framerate = wav_file.getframerate()
                frames = wav_file.getnframes()
                assert channels >= 1
                assert framerate >= 8000
                assert frames > 0
                duration_s = frames / float(framerate)
                assert 0.2 < duration_s < 20.0

        # Verify in-memory stdout synthesis left no temporary audio files behind
        assert list((tmp_path / "tts_tmp").iterdir()) == []
