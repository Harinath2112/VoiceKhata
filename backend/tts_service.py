"""Offline open-source TTS fallback service powered by eSpeak NG.

Provides free, offline speech synthesis for Telugu (te-IN), Hindi (hi-IN), and
English (en-IN) when the host browser/OS lacks a native voice for the requested
language. No paid APIs, keys, or internet access are required.
"""

from __future__ import annotations

import os
import re
import shutil
import struct
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

_LANGUAGE_VOICE_MAP = {
    "te-in": "te",
    "te": "te",
    "hi-in": "hi",
    "hi": "hi",
    "ta-in": "ta",
    "ta": "ta",
    "kn-in": "kn",
    "kn": "kn",
    "en-in": "en",
    "en-us": "en",
    "en-gb": "en",
    "en": "en",
}

_RUPEE_WORD_MAP = {
    "te": "రూపాయలు",
    "hi": "रुपये",
    "ta": "ரூபாய்",
    "kn": "ರೂಪಾಯಿ",
    "en": "rupees",
}

_MAX_TTS_CHARS = 600
_TTS_TIMEOUT_SECONDS = 8
_TTS_MAX_CONCURRENT = 4
_TTS_SEMAPHORE = threading.BoundedSemaphore(_TTS_MAX_CONCURRENT)


class TtsUnavailableError(RuntimeError):
    """Raised when eSpeak NG binary or voice data is not installed."""


class TtsBusyError(RuntimeError):
    """Raised when concurrent TTS synthesis capacity is temporarily saturated."""


class TtsSynthesisError(RuntimeError):
    """Raised when eSpeak NG fails to synthesize valid WAV audio."""


@dataclass(frozen=True)
class EspeakInstallation:
    executable: str
    data_root: Optional[str]


def resolve_espeak_installation() -> Optional[EspeakInstallation]:
    """Locate the eSpeak NG executable and optional portable data directory."""
    candidates: list[Path] = []

    env_path = os.getenv("VOICEKHATA_ESPEAK_PATH", "").strip()
    if env_path:
        candidates.append(Path(env_path))

    for cmd_name in ("espeak-ng", "espeak"):
        which_path = shutil.which(cmd_name)
        if which_path:
            candidates.append(Path(which_path))

    local_app_data = os.getenv("LOCALAPPDATA", "").strip()
    if local_app_data:
        base_local = Path(local_app_data) / "Programs" / "eSpeak-NG"
        candidates.extend(
            [
                base_local / "SourceDir" / "eSpeak NG" / "espeak-ng.exe",
                base_local / "espeak-ng.exe",
            ]
        )

    candidates.extend(
        [
            Path(r"C:\Program Files\eSpeak NG\espeak-ng.exe"),
            Path(r"C:\Program Files (x86)\eSpeak NG\espeak-ng.exe"),
            Path("/usr/bin/espeak-ng"),
            Path("/usr/local/bin/espeak-ng"),
        ]
    )

    seen: set[str] = set()
    for candidate in candidates:
        normalized = str(candidate)
        if normalized in seen:
            continue
        seen.add(normalized)
        if candidate.is_file():
            data_dir = candidate.parent / "espeak-ng-data"
            data_root = str(candidate.parent) if data_dir.is_dir() else None
            return EspeakInstallation(executable=normalized, data_root=data_root)

    return None


def map_language_to_voice(language: Optional[str]) -> str:
    """Normalize BCP-47 language code to an explicit eSpeak NG voice identifier."""
    normalized = (language or "en-IN").strip().lower().replace("_", "-")
    if normalized in _LANGUAGE_VOICE_MAP:
        return _LANGUAGE_VOICE_MAP[normalized]
    raise ValueError(f"Unsupported TTS language: {language!r}")


def prepare_tts_text(text: str, voice: str) -> str:
    """Normalize currency symbols and whitespace for clearer offline pronunciation."""
    cleaned = re.sub(r"\s+", " ", (text or "")).strip()
    if not cleaned:
        return ""
    rupee_word = _RUPEE_WORD_MAP.get(voice, "rupees")
    # Convert "₹750" to "750 రూపాయలు" / "750 रुपये" when not already spelled out
    cleaned = re.sub(
        r"₹\s*([0-9][0-9,]*(?:\.[0-9]+)?)(?!\s*(?:రూపాయ|रुपय|rupee))",
        lambda m: f"{m.group(1).replace(',', '')} {rupee_word}",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = cleaned.replace("₹", f" {rupee_word} ")
    return re.sub(r"\s+", " ", cleaned).strip()


def _patch_streaming_wav_sizes(raw_wav: bytes) -> bytes:
    """Patch RIFF and data chunk sizes emitted by eSpeak --stdout streaming output."""
    if len(raw_wav) < 44 or raw_wav[:4] != b"RIFF" or raw_wav[8:12] != b"WAVE":
        raise TtsSynthesisError("eSpeak NG did not return a valid RIFF/WAVE header.")

    buf = bytearray(raw_wav)
    struct.pack_into("<I", buf, 4, len(buf) - 8)

    data_offset = buf.find(b"data", 12)
    if data_offset != -1 and data_offset + 8 <= len(buf):
        data_size = len(buf) - (data_offset + 8)
        struct.pack_into("<I", buf, data_offset + 4, data_size)

    return bytes(buf)


def get_tts_status() -> dict[str, object]:
    """Report whether local eSpeak NG synthesis is available on this host."""
    installation = resolve_espeak_installation()
    if installation is None:
        return {
            "available": False,
            "engine": None,
            "voices": [],
        }
    return {
        "available": True,
        "engine": "espeak-ng",
        "voices": ["te", "hi", "ta", "kn", "en"],
    }


def synthesize_wav(text: str, language: str = "te-IN") -> tuple[bytes, str]:
    """Synthesize UTF-8 text into valid PCM WAV bytes using local eSpeak NG."""
    voice = map_language_to_voice(language)
    prepared = prepare_tts_text(text, voice)
    if not prepared:
        raise ValueError("Text to synthesize must not be empty.")
    if len(prepared) > _MAX_TTS_CHARS:
        prepared = prepared[:_MAX_TTS_CHARS]

    installation = resolve_espeak_installation()
    if installation is None:
        raise TtsUnavailableError("Local eSpeak NG speech engine is not available.")

    cmd = [installation.executable]
    if installation.data_root:
        cmd.append(f"--path={installation.data_root}")
    cmd.extend(["-v", voice, "-s", "150", "--stdout", "--stdin"])

    if not _TTS_SEMAPHORE.acquire(timeout=2.0):
        raise TtsBusyError("Speech synthesis service is busy. Please try again.")
    try:
        try:
            proc = subprocess.run(
                cmd,
                input=prepared.encode("utf-8"),
                capture_output=True,
                timeout=_TTS_TIMEOUT_SECONDS,
                check=False,
                shell=False,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise TtsSynthesisError(f"Failed to execute eSpeak NG: {exc}") from exc

        if proc.returncode != 0:
            err_msg = proc.stderr.decode("utf-8", errors="replace").strip()
            raise TtsSynthesisError(f"eSpeak NG exited with code {proc.returncode}: {err_msg}")

        wav_bytes = _patch_streaming_wav_sizes(proc.stdout)
        return wav_bytes, voice
    finally:
        _TTS_SEMAPHORE.release()
