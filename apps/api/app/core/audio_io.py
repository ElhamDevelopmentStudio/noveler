"""Centralized Audio I/O & Codec Fallback Decoder.

Provides a resilient audio decoding layer for voice reference uploads, STT ingestion,
and QA analysis:
- Fast path: parses standard PCM16 WAV directly via stdlib `wave` with zero subprocess overhead.
- Fallback path: transparently decodes compressed/mobile formats (`.m4a` Voice Memos,
  `.aac`, `.mp3`, `.ogg`/`.opus` WhatsApp/Telegram clips, `.flac`, `.webm`, `.wma`, etc.)
  into normalized PCM16 WAV via `ffmpeg`.
"""

from __future__ import annotations

import io
import os
import shutil
import subprocess
import wave
from dataclasses import dataclass

from novelova_core.exceptions import ValidationError
from novelova_core.logging import setup_logger

logger = setup_logger("novelova.audio_io")

DEFAULT_DECODE_TIMEOUT_S = 30.0
MAX_AUDIO_BYTES = 100 * 1024 * 1024  # 100 MB safety guard


@dataclass(frozen=True)
class DecodedAudioInfo:
    wav_bytes: bytes
    sample_rate: int
    channels: int
    duration_seconds: float
    used_ffmpeg_fallback: bool


def find_ffmpeg_binary() -> str | None:
    """Locate an executable `ffmpeg` binary on PATH or standard macOS/Linux paths."""
    binary = shutil.which("ffmpeg")
    if binary:
        return binary
    for candidate in ("/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg", "/usr/bin/ffmpeg"):
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return None


def _try_parse_pcm16_wav(
    raw_bytes: bytes,
    *,
    target_sr: int | None,
    mono: bool,
) -> DecodedAudioInfo | None:
    """Fast-path decode for already-valid PCM16 WAV bytes matching requested SR/channels."""
    if len(raw_bytes) < 44 or raw_bytes[:4] != b"RIFF" or raw_bytes[8:12] != b"WAVE":
        return None
    try:
        with wave.open(io.BytesIO(raw_bytes), "rb") as wf:
            sampwidth = wf.getsampwidth()
            channels = wf.getnchannels()
            sr = wf.getframerate()
            n_frames = wf.getnframes()
            if sampwidth != 2 or sr <= 0 or n_frames <= 0:
                return None
            if mono and channels != 1:
                return None
            if target_sr is not None and sr != target_sr:
                return None
            duration = round(n_frames / float(sr), 3)
            return DecodedAudioInfo(
                wav_bytes=raw_bytes,
                sample_rate=sr,
                channels=channels,
                duration_seconds=duration,
                used_ffmpeg_fallback=False,
            )
    except Exception:
        return None


def decode_audio_to_pcm16_wav(
    raw_bytes: bytes,
    *,
    filename: str | None = None,
    target_sr: int | None = 24000,
    mono: bool = True,
    timeout_seconds: float = DEFAULT_DECODE_TIMEOUT_S,
) -> DecodedAudioInfo:
    """Decode any supported audio bytes into clean PCM16 WAV bytes.

    Uses a zero-overhead stdlib `wave` fast path when the input is already matching
    PCM16 WAV, and falls back to `ffmpeg` for `.m4a`, `.aac`, `.mp3`, `.ogg`, `.opus`,
    `.flac`, `.webm`, stereo/float WAV, or other containers.
    """
    if not raw_bytes:
        raise ValidationError("Audio file is empty.")
    if len(raw_bytes) > MAX_AUDIO_BYTES:
        raise ValidationError("Audio file exceeds maximum supported size (100 MB).")

    fast = _try_parse_pcm16_wav(raw_bytes, target_sr=target_sr, mono=mono)
    if fast is not None:
        return fast

    ffmpeg_bin = find_ffmpeg_binary()
    if not ffmpeg_bin:
        raise ValidationError(
            "Audio requires transcoding (non-PCM16 WAV format such as M4A/MP3/OGG), "
            "but `ffmpeg` is not installed on this server."
        )

    cmd = [ffmpeg_bin, "-hide_banner", "-loglevel", "error", "-i", "pipe:0"]
    if mono:
        cmd.extend(["-ac", "1"])
    if target_sr is not None:
        cmd.extend(["-ar", str(int(target_sr))])
    cmd.extend(["-f", "wav", "-acodec", "pcm_s16le", "pipe:1"])

    try:
        proc = subprocess.run(
            cmd,
            input=raw_bytes,
            capture_output=True,
            timeout=timeout_seconds,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise ValidationError(
            f"Timed out decoding audio file '{filename or 'upload'}' via ffmpeg."
        ) from exc

    if proc.returncode != 0 or not proc.stdout:
        stderr_hint = (proc.stderr or b"").decode("utf-8", errors="ignore").strip()[:220]
        logger.warning(
            "ffmpeg fallback decode failed for '%s' (rc=%s): %s",
            filename or "upload",
            proc.returncode,
            stderr_hint,
        )
        raise ValidationError(
            f"Could not decode audio file '{filename or 'upload'}'. "
            f"Ensure it is a valid WAV, MP3, M4A, OGG/OPUS, or FLAC file. ({stderr_hint})"
        )

    try:
        with wave.open(io.BytesIO(proc.stdout), "rb") as wf:
            sr = wf.getframerate()
            channels = wf.getnchannels()
            n_frames = wf.getnframes()
            duration = round(n_frames / float(max(1, sr)), 3)
    except Exception as exc:
        raise ValidationError("ffmpeg produced unreadable WAV output.") from exc

    return DecodedAudioInfo(
        wav_bytes=proc.stdout,
        sample_rate=sr,
        channels=channels,
        duration_seconds=duration,
        used_ffmpeg_fallback=True,
    )


def probe_audio_duration_seconds(raw_bytes: bytes, *, filename: str | None = None) -> float:
    """Return the duration in seconds of any supported audio payload (WAV fast path + ffmpeg fallback)."""
    # Fast path for any valid PCM WAV regardless of sample rate or channels
    if len(raw_bytes) >= 44 and raw_bytes[:4] == b"RIFF" and raw_bytes[8:12] == b"WAVE":
        try:
            with wave.open(io.BytesIO(raw_bytes), "rb") as wf:
                sr = wf.getframerate()
                if sr > 0:
                    return round(wf.getnframes() / float(sr), 3)
        except Exception:
            pass
    decoded = decode_audio_to_pcm16_wav(raw_bytes, filename=filename, target_sr=None, mono=False)
    return decoded.duration_seconds
