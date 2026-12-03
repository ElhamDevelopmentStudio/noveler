"""Phase 4 tests: audio.cpp 80% VRAM guardrail, SHA-256 verification, and 6-metric Go/No-Go gate."""

from __future__ import annotations

import ast
import hashlib
import importlib.util
from pathlib import Path

from app.core.audio_cpp_probe import (
    AUDIO_CPP_MODEL_FOOTPRINTS,
    SixMetricBenchmarkSample,
    classify_model_fit,
    evaluate_benchmark_gate,
    probe_local_hardware,
    verify_binary_sha256,
)


def test_vram_guardrail_on_rtx_3070_ti_8gb():
    """On an 8 GB RTX 3070 Ti (~7.6 GB free), compact models fit comfortably while 1.7B Q8 is tight/too_large."""
    free_vram_mb = 7600

    v_kokoro, _, _ = classify_model_fit(
        AUDIO_CPP_MODEL_FOOTPRINTS["kokoro-82m"].estimated_peak_vram_mb, free_vram_mb
    )
    v_qwen06, _, _ = classify_model_fit(
        AUDIO_CPP_MODEL_FOOTPRINTS["qwen3-tts-0.6b-q8"].estimated_peak_vram_mb, free_vram_mb
    )
    v_qwen17_q8, _, _ = classify_model_fit(
        AUDIO_CPP_MODEL_FOOTPRINTS["qwen3-tts-1.7b-q8"].estimated_peak_vram_mb, free_vram_mb
    )
    v_qwen17_bf16, _, _ = classify_model_fit(
        AUDIO_CPP_MODEL_FOOTPRINTS["qwen3-tts-1.7b-bf16"].estimated_peak_vram_mb, free_vram_mb
    )

    assert v_kokoro == "fits_comfortably"
    assert v_qwen06 == "fits_comfortably"
    assert v_qwen17_q8 in ("tight", "too_large")
    assert v_qwen17_bf16 == "too_large"


def test_vram_guardrail_on_colab_t4_16gb():
    """On a 16 GB Colab T4 (~15 GB free), Qwen3 1.7B Q8_0 and BF16 both fit comfortably."""
    free_vram_mb = 15000
    v_q8, _, _ = classify_model_fit(
        AUDIO_CPP_MODEL_FOOTPRINTS["qwen3-tts-1.7b-q8"].estimated_peak_vram_mb, free_vram_mb
    )
    v_bf16, _, _ = classify_model_fit(
        AUDIO_CPP_MODEL_FOOTPRINTS["qwen3-tts-1.7b-bf16"].estimated_peak_vram_mb, free_vram_mb
    )
    assert v_q8 == "fits_comfortably"
    assert v_bf16 == "fits_comfortably"


def test_six_metric_gate_decisions():
    """Verify full_migration, hybrid_recommended, and stay_python gate outcomes."""
    py = SixMetricBenchmarkSample(
        runtime_name="python_batched",
        single_segment_latency_ms=8000,
        total_chapter_time_s=220.0,
        cold_start_overhead_s=120.0,
        max_concurrent_segs_per_min=27.2,
        peak_vram_mb=10200,
        blind_fidelity_passed=True,
    )

    # 1. Hybrid: C++ wins single-segment & cold start, Python wins 100-seg chapter
    cpp_hybrid = SixMetricBenchmarkSample(
        runtime_name="audio_cpp",
        single_segment_latency_ms=4800,
        total_chapter_time_s=515.0,
        cold_start_overhead_s=15.0,
        max_concurrent_segs_per_min=11.6,
        peak_vram_mb=7600,
        blind_fidelity_passed=True,
    )
    res_hybrid = evaluate_benchmark_gate(py, cpp_hybrid)
    assert res_hybrid["decision"] == "hybrid_recommended"
    assert res_hybrid["winners"]["1_single_segment_latency"] == "audio_cpp"
    assert res_hybrid["winners"]["2_total_chapter_time"] == "python_batched"

    # 2. Full migration: C++ wins both chapter time and latency + passes blind fidelity
    cpp_full = SixMetricBenchmarkSample(
        runtime_name="audio_cpp",
        single_segment_latency_ms=3200,
        total_chapter_time_s=185.0,
        cold_start_overhead_s=12.0,
        max_concurrent_segs_per_min=32.4,
        peak_vram_mb=7200,
        blind_fidelity_passed=True,
    )
    assert evaluate_benchmark_gate(py, cpp_full)["decision"] == "full_migration"

    # 3. Stay Python: blind fidelity fails even if C++ is faster
    cpp_bad_fidelity = SixMetricBenchmarkSample(
        runtime_name="audio_cpp",
        single_segment_latency_ms=2500,
        total_chapter_time_s=150.0,
        cold_start_overhead_s=10.0,
        max_concurrent_segs_per_min=40.0,
        peak_vram_mb=7000,
        blind_fidelity_passed=False,
    )
    assert evaluate_benchmark_gate(py, cpp_bad_fidelity)["decision"] == "stay_python"


def test_pinned_binary_sha256_and_colab_script_syntax(tmp_path: Path):
    fake_bin = tmp_path / "audiocpp_cli"
    payload = b"novelova-pinned-binary-test"
    fake_bin.write_bytes(payload)
    good_hash = hashlib.sha256(payload).hexdigest()
    assert verify_binary_sha256(fake_bin, good_hash) is True
    assert verify_binary_sha256(fake_bin, "0" * 64) is False

    # Verify generated Colab benchmark script is valid Python
    script_path = Path(__file__).resolve().parents[1] / "scripts" / "benchmark_audio_cpp_gate.py"
    spec = importlib.util.spec_from_file_location("benchmark_audio_cpp_gate", script_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    colab_src = mod.build_colab_benchmark_script("litrpg_fantasy")
    ast.parse(colab_src)


def test_live_local_hardware_probe_returns_structured_report():
    report = probe_local_hardware()
    assert len(report.devices) >= 1
    assert len(report.model_fits) == len(AUDIO_CPP_MODEL_FOOTPRINTS)
