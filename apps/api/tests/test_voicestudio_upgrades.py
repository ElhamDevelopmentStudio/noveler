"""Tests for the 6 VoiceStudio-inspired upgrades adopted cleanly into Novelova."""

from __future__ import annotations

import io
import math
import shutil
import subprocess
import wave
from array import array
from types import SimpleNamespace

from app.core.audio_cpp_probe import (
    HardwareDeviceInfo,
    HardwareProbeReport,
    ModelFitResult,
)
from app.core.audio_io import decode_audio_to_pcm16_wav, probe_audio_duration_seconds
from app.core.ssml_lite import (
    apply_structured_prosody_hints,
    expand_spelled_text,
    has_ssml_lite_tags,
    parse_ssml_lite,
    sanitize_structured_prosody_hints,
    split_text_bracket_safe,
    strip_ssml_lite_tags,
)
from app.core.tts_catalog import (
    TTS_MODELS_CATALOG,
    check_engine_compatibility,
    get_model_spec,
    list_compatible_models,
    normalize_text_for_engine,
)
from app.services.audio_qa import clean_voice_reference_wav_bytes
from app.services.kaggle_worker import KaggleWorkerService, build_kaggle_worker_script
from app.services.local_audio_cpp import select_execution_runtime
from app.services.parser import ManuscriptParserService as ParserService


def _make_sine_wav(duration_s: float = 0.5, sr: int = 24000, channels: int = 1) -> bytes:
    n = int(sr * duration_s)
    pcm = array("h")
    for i in range(n):
        val = int(12000 * math.sin(2.0 * math.pi * 440.0 * i / sr))
        for _ in range(channels):
            pcm.append(val)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    return buf.getvalue()


def _make_minimal_pdf(text: str) -> bytes:
    """Create a valid single-page text PDF in memory without external fixtures."""
    safe = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = f"BT /F1 12 Tf 72 720 Td ({safe}) Tj ET".encode("latin-1")
    objects = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>\nendobj\n",
        f"4 0 obj\n<< /Length {len(stream)} >>\nstream\n".encode("latin-1")
        + stream
        + b"\nendstream\nendobj\n",
        b"5 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objects:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode("latin-1"))
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("latin-1"))
    out.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode(
            "latin-1"
        )
    )
    return bytes(out)


# --- Upgrade 1: Inline SSML-Lite & Bracket-Safe Chunking ---


def test_ssml_lite_parses_pauses_speed_emphasis_and_spell():
    text = (
        "Doors closed. [pause 750ms] "
        "[slow] Code [spell]X-9-A-7[/spell] activated. [/slow] "
        "[fast] Run now! [/fast] "
        "[emphasis] Do not look back. [/emphasis]"
    )
    assert has_ssml_lite_tags(text)
    spans = parse_ssml_lite(text)

    kinds = [s.kind for s in spans]
    assert "pause" in kinds
    pause_span = next(s for s in spans if s.kind == "pause")
    assert pause_span.pause_ms == 750

    spelled_span = next(s for s in spans if s.spelled)
    assert spelled_span.text == "X, nine, A, seven"
    assert spelled_span.speed <= 0.92

    fast_span = next(s for s in spans if s.speed > 1.1)
    assert fast_span.text == "Run now!"

    emph_span = next(s for s in spans if s.emphasis)
    assert emph_span.text == "Do not look back."

    plain = strip_ssml_lite_tags(text)
    assert "[" not in plain and "]" not in plain
    assert "X, nine, A, seven" in plain


def test_expand_spelled_text():
    assert expand_spelled_text("A-E-G-I-S") == "A, E, G, I, S"
    assert expand_spelled_text("X-9-A-7") == "X, nine, A, seven"


def test_split_text_bracket_safe_never_slices_tags():
    text = (
        "The corridor stretched onward for miles without a single torch burning in the sconces "
        "[pause 650ms] while the iron machinery groaned steadily beneath their boots and echoed "
        "through the vaulted chamber [pause 1.2s] until the final seal gave way."
    )
    chunks = split_text_bracket_safe(text, max_chars=95)
    assert len(chunks) >= 2
    for c in chunks:
        assert c.count("[") == c.count("]"), f"Broken bracket tag in chunk: {c!r}"
    rejoined = " ".join(chunks)
    assert "[pause 650ms]" in rejoined
    assert "[pause 1.2s]" in rejoined


# --- Upgrade 2 & 5: Engine Capability Matrix, Tag Normalizer & Opt-in OmniVoice ---


def test_engine_capabilities_and_opt_in_omnivoice():
    assert get_model_spec(None).id == "qwen3-tts"
    assert TTS_MODELS_CATALOG["qwen3-tts"].is_default is True

    omni = get_model_spec("omnivoice")
    assert omni.id == "omnivoice"
    assert omni.is_default is False
    assert omni.capabilities.supports_multilingual is True
    assert omni.capabilities.language_count == 646
    assert omni.capabilities.supports_voice_cloning is True

    # Compatibility filtering: Kokoro does not support zero-shot cloning
    ok, reasons = check_engine_compatibility("kokoro-82m", require_cloning=True)
    assert not ok
    assert any("cloning" in r.lower() for r in reasons)

    cloning_models = [m.id for m in list_compatible_models(require_cloning=True)]
    assert "qwen3-tts" in cloning_models
    assert "omnivoice" in cloning_models
    assert "kokoro-82m" not in cloning_models

    # KaggleWorkerService resolves omnivoice without changing qwen3-tts default
    u_omni = SimpleNamespace(preferred_tts_model="omnivoice")
    assert KaggleWorkerService.get_user_tts_model(u_omni) == "omnivoice"
    u_def = SimpleNamespace(preferred_tts_model="")
    assert KaggleWorkerService.get_user_tts_model(u_def) == "qwen3-tts"


def test_normalize_text_for_engine_preserves_ssml_and_native_tags():
    raw = "[whisper] Stay quiet. [pause 600ms] [sigh] [slow] Watch the door. [/slow] [laugh]"

    qwen_txt, qwen_cues = normalize_text_for_engine(raw, "qwen3-tts")
    assert "[whisper]" not in qwen_txt
    assert "[sigh]" not in qwen_txt
    assert "[laugh]" not in qwen_txt
    assert "[pause 600ms]" in qwen_txt
    assert "[slow]" in qwen_txt and "[/slow]" in qwen_txt
    assert "whisper" in qwen_cues and "sigh" in qwen_cues

    cb_txt, cb_cues = normalize_text_for_engine(raw, "chatterbox-turbo")
    assert "[sigh]" in cb_txt
    assert "[laugh]" in cb_txt
    assert "[whisper]" not in cb_txt
    assert "whisper" in cb_cues


# --- Upgrade 3: Real Bounded Text-PDF Extraction ---


def test_pdf_manuscript_extraction():
    pdf_bytes = _make_minimal_pdf("Chapter 1 The Iron Observatory")
    extracted = ParserService.read_manuscript_bytes(pdf_bytes, "sample_novel.pdf")
    assert "Chapter 1" in extracted
    assert "Iron Observatory" in extracted

    # Bounded char truncation works cleanly
    truncated = ParserService.extract_from_pdf_bytes(pdf_bytes, max_chars=9)
    assert len(truncated) == 9

    # Corrupt PDF returns empty string safely without raising
    assert ParserService.extract_from_pdf_bytes(b"not a real pdf") == ""


# --- Upgrade 4: Apple Silicon mlx-audio Hybrid Routing ---


def test_mlx_audio_hybrid_routing_guardrails():
    mac_probe = HardwareProbeReport(
        probe_source="macos_metal_sysctl",
        audiocpp_binary_found=False,
        pinned_release="v0.1.0",
        devices=[
            HardwareDeviceInfo(
                name="Apple M3 Max (Unified Memory)",
                backend="metal",
                total_vram_mb=36864,
                free_vram_mb=25800,
                is_unified_memory=True,
            )
        ],
        model_fits=[],
        mlx_audio_available=True,
        mlx_model_fits=[
            ModelFitResult(
                model_id="qwen3-tts",
                display_name="Qwen3-TTS 1.7B Base (MLX 8-bit)",
                estimated_peak_vram_mb=5200,
                verdict="fits_comfortably",
                badge_label="Fits comfortably",
                utilization_ratio=0.202,
            )
        ],
    )

    small_route = select_execution_runtime(segment_count=4, model_id="qwen3-tts", probe=mac_probe)
    assert small_route.target == "mlx_audio_local"

    chapter_route = select_execution_runtime(
        segment_count=80, model_id="qwen3-tts", probe=mac_probe
    )
    assert chapter_route.target == "colab_python_batched"

    disabled_route = select_execution_runtime(
        segment_count=2, model_id="qwen3-tts", probe=mac_probe, prefer_local=False
    )
    assert disabled_route.target == "colab_python_batched"


# --- Upgrade 6: Centralized audio_io Codec Fallback ---


def test_audio_io_fast_path_and_ffmpeg_fallback():
    wav_24k = _make_sine_wav(duration_s=0.5, sr=24000, channels=1)
    fast = decode_audio_to_pcm16_wav(wav_24k, filename="ref.wav", target_sr=24000, mono=True)
    assert fast.used_ffmpeg_fallback is False
    assert fast.sample_rate == 24000
    assert fast.channels == 1
    assert abs(fast.duration_seconds - 0.5) < 0.05
    assert abs(probe_audio_duration_seconds(wav_24k) - 0.5) < 0.05

    if shutil.which("ffmpeg"):
        # Encode to MP3 in memory and verify seamless fallback decoding + reference cleaning
        proc = subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", "pipe:0", "-f", "mp3", "pipe:1"],
            input=wav_24k,
            capture_output=True,
            check=True,
        )
        mp3_bytes = proc.stdout
        decoded = decode_audio_to_pcm16_wav(
            mp3_bytes, filename="memo.mp3", target_sr=24000, mono=True
        )
        assert decoded.used_ffmpeg_fallback is True
        assert decoded.sample_rate == 24000
        assert decoded.channels == 1

        cleaned_wav, metrics = clean_voice_reference_wav_bytes(mp3_bytes, filename="memo.mp3")
        assert cleaned_wav[:4] == b"RIFF"
        assert "before" in metrics and "after" in metrics


def test_worker_script_compiles_cleanly():
    for model_id in ("qwen3-tts", "cosyvoice-3", "indextts-2.5", "chatterbox-turbo", "kokoro-82m"):
        script = build_kaggle_worker_script(
            job_id="test-job",
            project_id="test-proj",
            tts_model=model_id,
            r2_endpoint="https://example.com",
            r2_access_key="ak",
            r2_secret_key="sk",
            r2_bucket="novelova",
        )
        compile(script, f"kaggle_worker_{model_id}.py", "exec")
        assert "_normalize_engine_tags_worker" in script
        assert "_parse_ssml_lite_worker" in script
        assert "_apply_prosody_hints_worker" in script


def test_structured_prosody_hints_guardrails_and_application():
    text = "The clearance code X-9-A-7 flashed once, then the ancient cipher A-E-G-I-S sealed the vault."
    hints = sanitize_structured_prosody_hints(
        text,
        raw_spell_tokens=["X-9-A-7", "A-E-G-I-S", "vault", "HALLUCINATED-99"],
        raw_inline_pause={"after_text": "flashed once,", "pause_ms": 650},
    )
    # Ordinary words ("vault") and non-verbatim tokens ("HALLUCINATED-99") are strictly rejected
    assert hints["spell_tokens"] == ["X-9-A-7", "A-E-G-I-S"]
    assert hints["inline_pause"] == {"after_text": "flashed once,", "pause_ms": 650}

    # End-of-segment pause anchor is rejected (handled by inter-segment pause_after_ms instead)
    end_hints = sanitize_structured_prosody_hints(
        text,
        raw_inline_pause={"after_text": "sealed the vault.", "pause_ms": 700},
    )
    assert "inline_pause" not in end_hints

    # Non-destructive synthesis-time injection works cleanly and feeds SSML-lite parser
    applied = apply_structured_prosody_hints(text, hints)
    assert "[spell]X-9-A-7[/spell]" in applied
    assert "[spell]A-E-G-I-S[/spell]" in applied
    assert "flashed once, [pause 650ms]" in applied
    spans = parse_ssml_lite(applied)
    assert any(s.kind == "pause" and s.pause_ms == 650 for s in spans)
    assert any(s.spelled and s.text == "X, nine, A, seven" for s in spans)
