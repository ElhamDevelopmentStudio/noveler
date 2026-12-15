"""Qwen3-TTS production throughput utilities (Spec 5A v2.1).

Provides:
- Order-preserving speaker-grouped, length-sorted sub-batch planning.
- Tokenizer-aware dynamic speech-token budget estimation (avoiding both
  short-utterance EOS hangs and premature long-utterance truncation).
- Conservative KV-cache VRAM initial batch-size heuristic (calibrated via
  actual peak VRAM telemetry with automatic OOM halving).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, TypeVar

T = TypeVar("T")


@dataclass(frozen=True)
class Qwen3BatchItem:
    segment_id: str
    order_index: int
    chunk_index: int
    speaker_key: str
    text: str
    token_count: int


def count_text_tokens(text: str, tokenizer: Any | None = None) -> int:
    """Estimate input text tokens using the actual model tokenizer when available."""
    cleaned = (text or "").strip()
    if not cleaned:
        return 0
    if tokenizer is not None:
        try:
            if hasattr(tokenizer, "encode"):
                ids = tokenizer.encode(cleaned, add_special_tokens=False)
                if isinstance(ids, (list, tuple)) and len(ids) > 0:
                    return len(ids)
            elif callable(tokenizer):
                out = tokenizer(cleaned)
                ids = out.get("input_ids") if isinstance(out, dict) else None
                if ids is not None:
                    return len(ids[0]) if isinstance(ids[0], (list, tuple)) else len(ids)
        except Exception:
            pass
    # Conservative fallback when tokenizer is unavailable (~1.4 subwords/word)
    words = cleaned.split()
    return max(1, int(round(len(words) * 1.4)))


def compute_speech_token_budget(
    text: str,
    *,
    tokenizer: Any | None = None,
    min_new_tokens: int = 64,
    max_new_tokens: int = 2048,
    speech_tokens_per_text_token: float = 14.0,
    safety_margin: float = 1.35,
) -> int:
    """Compute a conservative dynamic `max_new_tokens` budget for Qwen3-TTS (12Hz codec).

    At 12 Hz, 1 second of speech = 12 codec steps:
    - A 1-word utterance ("No!") needs ~10-25 steps -> `min_new_tokens=64` (~5.3s ceiling)
      prevents runaway 2048-token (~170s) hangs while preserving expressive delivery.
    - Longer sentences scale linearly with actual tokenizer length * safety margin.
    """
    n_toks = count_text_tokens(text, tokenizer=tokenizer)
    if n_toks <= 0:
        return min_new_tokens
    estimated = int(round(n_toks * float(speech_tokens_per_text_token) * float(safety_margin)))
    return max(int(min_new_tokens), min(int(max_new_tokens), estimated))


def estimate_initial_qwen3_batch_size(
    *,
    free_vram_bytes: int,
    num_layers: int,
    num_kv_heads: int,
    head_dim: int,
    clone_tokens: int = 0,
    max_text_tokens: int = 128,
    max_new_tokens: int = 1024,
    dtype_bytes: int = 2,
    safety_factor: float = 2.2,
    vram_utilization_cap: float = 0.70,
    hard_max_batch: int = 24,
) -> int:
    """Compute a conservative initial batch-size suggestion from live free VRAM.

    Treated strictly as an initial heuristic; callers MUST monitor peak VRAM and
    halve batch size on OOM.
    """
    if free_vram_bytes <= 0 or num_layers <= 0 or num_kv_heads <= 0 or head_dim <= 0:
        return 1
    kv_per_token = num_layers * 2 * num_kv_heads * head_dim * max(1, dtype_bytes)
    total_tokens = 16 + max(0, clone_tokens) + max(1, max_text_tokens) + max(64, max_new_tokens)
    mem_per_seq = total_tokens * kv_per_token * max(1.0, float(safety_factor))
    budget = int(free_vram_bytes * max(0.1, min(0.85, float(vram_utilization_cap))))
    return max(1, min(hard_max_batch, int(budget // max(1, mem_per_seq))))


def build_speaker_length_sub_batches(
    items: Sequence[Qwen3BatchItem],
    *,
    max_batch_items: int = 12,
    min_sub_batch_size: int = 4,
    length_ratio: float = 5.0,
) -> list[list[Qwen3BatchItem]]:
    """Group items by speaker_key, sort by token_count, and split into length-bounded sub-batches.

    Original `(segment_id, order_index, chunk_index)` metadata is preserved on every item
    so callers can reassemble outputs in exact chapter order.
    """
    if not items:
        return []

    max_items = max(1, int(max_batch_items))
    min_sb = max(1, int(min_sub_batch_size))
    ratio = max(1.0, float(length_ratio))

    # Preserve first-seen speaker order for deterministic execution
    grouped: dict[str, list[Qwen3BatchItem]] = {}
    for item in items:
        grouped.setdefault(item.speaker_key, []).append(item)

    sub_batches: list[list[Qwen3BatchItem]] = []
    for _spk, group in grouped.items():
        # Sort by token_count ascending (stable tie-break by order_index, chunk_index)
        sorted_group = sorted(group, key=lambda x: (x.token_count, x.order_index, x.chunk_index))
        start = 0
        for i in range(1, len(sorted_group)):
            shortest = max(1, sorted_group[start].token_count)
            span_len = i - start
            should_split = False
            if span_len >= max_items:
                should_split = True
            elif span_len >= min_sb and sorted_group[i].token_count > ratio * shortest:
                should_split = True

            if should_split:
                sub_batches.append(sorted_group[start:i])
                start = i
        sub_batches.append(sorted_group[start:])

    return sub_batches


def reassemble_ordered_results(
    results_by_key: dict[tuple[str, int, int], T],
    original_items: Sequence[Qwen3BatchItem],
) -> list[T]:
    """Map out-of-order sub-batch outputs back into exact original chapter sequence."""
    ordered: list[T] = []
    for item in original_items:
        key = (item.segment_id, item.order_index, item.chunk_index)
        if key not in results_by_key:
            raise KeyError(f"Missing synthesized output for segment key {key}")
        ordered.append(results_by_key[key])
    return ordered


def should_enable_codec_compile(
    *,
    feature_flag_enabled: bool,
    using_faster_cuda_graphs: bool,
    cuda_major: int,
    cuda_minor: int,
    triton_available: bool,
    total_segments: int,
    min_segments_threshold: int = 40,
) -> bool:
    """Gate torch.compile on the 12Hz codec decoder behind explicit hardware & workload checks."""
    if not feature_flag_enabled:
        return False
    if using_faster_cuda_graphs:
        return False
    if not triton_available:
        return False
    if (cuda_major, cuda_minor) < (7, 5):
        return False
    return int(total_segments) >= int(min_segments_threshold)


def run_with_oom_halving(
    batch: Sequence[T],
    fn: Callable[[Sequence[T]], list[Any]],
    *,
    on_oom_cleanup: Callable[[], None] | None = None,
) -> list[Any]:
    """Execute `fn(batch)`, recursively halving batch size down to 1 on CUDA OOM."""
    try:
        return fn(batch)
    except RuntimeError as exc:
        if "out of memory" not in str(exc).lower() or len(batch) <= 1:
            raise
        if on_oom_cleanup:
            on_oom_cleanup()
        mid = len(batch) // 2
        left = run_with_oom_halving(batch[:mid], fn, on_oom_cleanup=on_oom_cleanup)
        right = run_with_oom_halving(batch[mid:], fn, on_oom_cleanup=on_oom_cleanup)
        return left + right
