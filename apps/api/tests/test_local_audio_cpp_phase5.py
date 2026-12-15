"""Phase 5 tests: SessionDriftGuard, hybrid local/Colab routing, and SSE streaming auditions."""

from __future__ import annotations

import json

import pytest
from app.core.audio_cpp_probe import (
    AUDIO_CPP_PINNED_RELEASE,
    HardwareDeviceInfo,
    HardwareProbeReport,
    ModelFitResult,
)
from app.services.local_audio_cpp import (
    SessionDriftGuard,
    select_execution_runtime,
    stream_audition_sse,
)


def _mock_probe(
    binary_found: bool, qwen06_verdict: str = "fits_comfortably"
) -> HardwareProbeReport:
    return HardwareProbeReport(
        probe_source="audiocpp_cli" if binary_found else "macos_metal_sysctl",
        audiocpp_binary_found=binary_found,
        pinned_release=AUDIO_CPP_PINNED_RELEASE,
        devices=[
            HardwareDeviceInfo(
                name="Test GPU",
                backend="cuda",
                total_vram_mb=8192,
                free_vram_mb=7600,
            )
        ],
        model_fits=[
            ModelFitResult(
                model_id="qwen3-tts-0.6b-q8",
                display_name="Qwen3-TTS 0.6B (Q8_0)",
                estimated_peak_vram_mb=3500,
                verdict=qwen06_verdict,  # type: ignore[arg-type]
                badge_label="Fits comfortably",
                utilization_ratio=0.46,
            ),
            ModelFitResult(
                model_id="qwen3-tts-1.7b-bf16",
                display_name="Qwen3-TTS 1.7B (BF16)",
                estimated_peak_vram_mb=10200,
                verdict="too_large",
                badge_label="Too large",
                utilization_ratio=1.34,
            ),
        ],
    )


def test_session_drift_guard_auto_recycles():
    guard = SessionDriftGuard(max_generations_per_session=3, max_session_age_seconds=1800)
    assert guard.snapshot().recycle_count == 0

    guard.record_generation()
    guard.record_generation()
    assert guard.generations_in_session == 2
    assert guard.recycle_count == 0

    # 3rd generation triggers automatic recycle
    snap = guard.record_generation()
    assert snap.generations_in_session == 0
    assert snap.recycle_count == 1


def test_hybrid_router_respects_binary_vram_and_batch_size():
    # 1. Binary missing -> Colab
    r_missing = select_execution_runtime(
        segment_count=4, model_id="qwen3-tts-0.6b-q8", probe=_mock_probe(binary_found=False)
    )
    assert r_missing.target == "colab_python_batched"

    # 2. Binary present + comfortable VRAM + small batch (<=15) -> local audio.cpp
    r_local = select_execution_runtime(
        segment_count=8, model_id="qwen3-tts-0.6b-q8", probe=_mock_probe(binary_found=True)
    )
    assert r_local.target == "audio_cpp_local"

    # 3. Full chapter (100 segments) -> Colab Python batching wins
    r_full = select_execution_runtime(
        segment_count=100, model_id="qwen3-tts-0.6b-q8", probe=_mock_probe(binary_found=True)
    )
    assert r_full.target == "colab_python_batched"

    # 4. Model exceeds 80% VRAM guardrail -> Colab
    r_vram = select_execution_runtime(
        segment_count=2, model_id="qwen3-tts-1.7b-bf16", probe=_mock_probe(binary_found=True)
    )
    assert r_vram.target == "colab_python_batched"


@pytest.mark.asyncio
async def test_sse_audition_stream_emits_meta_chunks_and_done():
    events: list[tuple[str, dict]] = []
    async for raw_frame in stream_audition_sse(
        text="Hold the breach! None of us will see dawn!",
        model_id="pocket-tts-q8",
        allow_dev_offline=True,
    ):
        lines = [ln for ln in raw_frame.strip().splitlines() if ln]
        ev_name = lines[0].replace("event:", "").strip()
        ev_data = json.loads(lines[1].replace("data:", "", 1).strip())
        events.append((ev_name, ev_data))

    assert events[0][0] == "meta"
    assert events[0][1]["sample_rate"] == 24000
    chunk_events = [e for e in events if e[0] == "audio_chunk"]
    assert len(chunk_events) >= 2
    assert chunk_events[0][1]["pcm_base64"]
    assert events[-1][0] == "done"
    assert events[-1][1]["first_chunk_ms"] is not None
