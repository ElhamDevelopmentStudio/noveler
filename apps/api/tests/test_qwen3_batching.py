"""Tests for Phase 6 (Spec 5A): Qwen3-TTS Order-Preserving Sub-Batching, Token Budget & VRAM Cap."""

from app.core.qwen3_batching import (
    Qwen3BatchItem,
    build_speaker_length_sub_batches,
    compute_speech_token_budget,
    estimate_initial_qwen3_batch_size,
    reassemble_ordered_results,
    run_with_oom_halving,
    should_enable_codec_compile,
)


class _FakeTokenizer:
    def encode(self, text: str, add_special_tokens: bool = False) -> list[int]:
        return list(range(len(text.split()) * 2))


def test_length_sorted_sub_batching_preserves_exact_original_chapter_order():
    """Shuffled speaker-grouped, length-sorted GPU execution MUST reconstruct exact chapter order."""
    original_items = [
        Qwen3BatchItem(
            "seg_0", 0, 0, "elena", "A very long dramatic speech with many clauses.", 24
        ),
        Qwen3BatchItem("seg_1", 1, 0, "marcus", "Wait.", 2),
        Qwen3BatchItem("seg_2", 2, 0, "elena", "No!", 1),
        Qwen3BatchItem("seg_3", 3, 0, "elena", "Tell me what happened.", 8),
        Qwen3BatchItem(
            "seg_4", 4, 0, "marcus", "I saw the lantern flicker along the far corridor.", 18
        ),
    ]

    sub_batches = build_speaker_length_sub_batches(
        original_items, max_batch_items=4, min_sub_batch_size=2, length_ratio=5.0
    )

    # Inside Elena's batches, shortest ("No!", 1) executes before longest (24)
    elena_exec_order = [
        it.segment_id for sb in sub_batches for it in sb if it.speaker_key == "elena"
    ]
    assert elena_exec_order == ["seg_2", "seg_3", "seg_0"]

    # Simulate out-of-order GPU execution and reassembly
    results_by_key = {}
    for sb in sub_batches:
        for it in sb:
            results_by_key[(it.segment_id, it.order_index, it.chunk_index)] = (
                f"audio:{it.segment_id}"
            )

    reconstructed = reassemble_ordered_results(results_by_key, original_items)
    assert reconstructed == [
        "audio:seg_0",
        "audio:seg_1",
        "audio:seg_2",
        "audio:seg_3",
        "audio:seg_4",
    ]


def test_tokenizer_aware_speech_token_budget_bounds():
    tok = _FakeTokenizer()
    # 1-word utterance -> hits min_new_tokens=64 (NOT 256 or 2048)
    assert compute_speech_token_budget("No!", tokenizer=tok) == 64
    # Medium sentence -> scales proportionally above min
    med = compute_speech_token_budget("Tell me what happened at the harbor tonight.", tokenizer=tok)
    assert 64 < med < 2048
    # Very long paragraph -> clamped at max_new_tokens=2048
    long_text = " ".join(["word"] * 200)
    assert compute_speech_token_budget(long_text, tokenizer=tok) == 2048


def test_vram_initial_batch_heuristic_conservative_scaling():
    small_gpu = estimate_initial_qwen3_batch_size(
        free_vram_bytes=4 * 1024**3,
        num_layers=28,
        num_kv_heads=8,
        head_dim=128,
        max_new_tokens=1024,
    )
    large_gpu = estimate_initial_qwen3_batch_size(
        free_vram_bytes=20 * 1024**3,
        num_layers=28,
        num_kv_heads=8,
        head_dim=128,
        max_new_tokens=1024,
    )
    assert small_gpu >= 1
    assert large_gpu >= small_gpu
    assert large_gpu <= 24


def test_oom_halving_recovers_cleanly_without_dropping_items():
    cleanups = 0

    def _cleanup():
        nonlocal cleanups
        cleanups += 1

    def _flaky_gpu_fn(batch):
        if len(batch) > 2:
            raise RuntimeError("CUDA out of memory. Tried to allocate 2.00 GiB")
        return [f"ok:{x}" for x in batch]

    outs = run_with_oom_halving([1, 2, 3, 4, 5], _flaky_gpu_fn, on_oom_cleanup=_cleanup)
    assert outs == ["ok:1", "ok:2", "ok:3", "ok:4", "ok:5"]
    assert cleanups >= 2


def test_codec_compile_gate_respects_all_conditions():
    # Disabled by default when feature flag is False
    assert not should_enable_codec_compile(
        feature_flag_enabled=False,
        using_faster_cuda_graphs=False,
        cuda_major=8,
        cuda_minor=9,
        triton_available=True,
        total_segments=100,
    )
    # Disabled when faster-qwen3-tts CUDA graphs are active
    assert not should_enable_codec_compile(
        feature_flag_enabled=True,
        using_faster_cuda_graphs=True,
        cuda_major=8,
        cuda_minor=9,
        triton_available=True,
        total_segments=100,
    )
    # Disabled on Pascal (SM 6.0) or short jobs (<40 segs)
    assert not should_enable_codec_compile(
        feature_flag_enabled=True,
        using_faster_cuda_graphs=False,
        cuda_major=6,
        cuda_minor=0,
        triton_available=True,
        total_segments=100,
    )
    assert not should_enable_codec_compile(
        feature_flag_enabled=True,
        using_faster_cuda_graphs=False,
        cuda_major=7,
        cuda_minor=5,
        triton_available=True,
        total_segments=10,
    )
    # Enabled on T4/L4 (SM >= 7.5) with Triton and >= 40 segs when flag is True
    assert should_enable_codec_compile(
        feature_flag_enabled=True,
        using_faster_cuda_graphs=False,
        cuda_major=7,
        cuda_minor=5,
        triton_available=True,
        total_segments=45,
    )
