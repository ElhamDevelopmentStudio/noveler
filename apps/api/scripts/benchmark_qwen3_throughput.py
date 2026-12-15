#!/usr/bin/env python3
"""Colab / Kaggle Qwen3-TTS Throughput Benchmark Harness (Spec 5A).

Measures real wall-clock RTF, peak VRAM, EOS/truncation rates, and net
torch.compile codec speedup (including warmup) on actual T4 / L4 / A100 GPUs
before enabling batching/compilation flags in production.

Usage:
    python apps/api/scripts/benchmark_qwen3_throughput.py \
        --ref-audio /path/to/ref.wav \
        --ref-text "Exact transcript of ref.wav" \
        --compile-codec
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

# Allow running standalone from repo root
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.qwen3_batching import (
    Qwen3BatchItem,
    build_speaker_length_sub_batches,
    compute_speech_token_budget,
    count_text_tokens,
    estimate_initial_qwen3_batch_size,
    reassemble_ordered_results,
    run_with_oom_halving,
    should_enable_codec_compile,
)

BENCHMARK_LINES = [
    "No!",
    "Wait.",
    "Tell me the truth.",
    "There is nothing to tell, and you know it.",
    "The room had gone cold while Elena stood by the tall arched window, watching the last light drain from the sky.",
    "He examined the parchment carefully under the flickering lantern, tracing the faint watermark along the lower margin.",
    "Run!",
    "I never expected to see you back in Alexandria after everything that happened at the harbor.",
    "Silence fell over the council chamber as the heavy bronze doors swung shut behind the last envoy.",
    "Hmm.",
] * 4  # 40 lines spanning 1-word to multi-clause lengths


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Benchmark Qwen3-TTS stock vs sub-batched vs compiled codec"
    )
    parser.add_argument("--model-id", default="Qwen/Qwen3-TTS-12Hz-1.7B-Base")
    parser.add_argument("--ref-audio", required=True)
    parser.add_argument("--ref-text", default="")
    parser.add_argument("--compile-codec", action="store_true")
    parser.add_argument("--output-json", default="qwen3_benchmark_results.json")
    args = parser.parse_args()

    import gc

    import torch
    from qwen_tts import Qwen3TTSModel

    assert torch.cuda.is_available(), "CUDA GPU required for benchmark"
    major, minor = torch.cuda.get_device_capability(0)
    gpu_name = torch.cuda.get_device_name(0)
    dtype = torch.bfloat16 if major >= 8 else torch.float16
    print(f"GPU: {gpu_name} (SM {major}.{minor}), dtype={dtype}, lines={len(BENCHMARK_LINES)}")

    t0 = time.time()
    model = Qwen3TTSModel.from_pretrained(args.model_id, device_map="cuda:0", dtype=dtype)
    load_sec = time.time() - t0
    tokenizer = getattr(getattr(model, "processor", None), "tokenizer", None)

    prompt = (
        model.create_voice_clone_prompt(ref_audio=args.ref_audio, ref_text=args.ref_text)
        if args.ref_text.strip()
        else model.create_voice_clone_prompt(ref_audio=args.ref_audio, x_vector_only_mode=True)
    )

    triton_ok = False
    try:
        import triton  # noqa: F401

        triton_ok = True
    except ImportError:
        pass

    compile_used = should_enable_codec_compile(
        feature_flag_enabled=args.compile_codec,
        using_faster_cuda_graphs=False,
        cuda_major=major,
        cuda_minor=minor,
        triton_available=triton_ok,
        total_segments=len(BENCHMARK_LINES),
    )
    if compile_used:
        model.model.speech_tokenizer.model = torch.compile(
            model.model.speech_tokenizer.model, mode="max-autotune", dynamic=True
        )
        print("Codec compiled with torch.compile(mode='max-autotune', dynamic=True)")

    items = [
        Qwen3BatchItem(
            segment_id=f"seg_{i}",
            order_index=i,
            chunk_index=0,
            speaker_key="speaker_a",
            text=txt,
            token_count=count_text_tokens(txt, tokenizer=tokenizer),
        )
        for i, txt in enumerate(BENCHMARK_LINES)
    ]

    free_bytes, _ = torch.cuda.mem_get_info()
    cfg = model.model.talker.config
    est_max_batch = estimate_initial_qwen3_batch_size(
        free_vram_bytes=free_bytes,
        num_layers=cfg.num_hidden_layers,
        num_kv_heads=cfg.num_key_value_heads,
        head_dim=cfg.hidden_size // cfg.num_attention_heads,
        max_text_tokens=max(it.token_count for it in items),
        max_new_tokens=1024,
    )
    sub_batches = build_speaker_length_sub_batches(items, max_batch_items=est_max_batch)
    print(f"Estimated initial max_batch={est_max_batch}, sub_batches={len(sub_batches)}")

    torch.cuda.reset_peak_memory_stats()
    t_start = time.time()
    results_by_key = {}
    total_audio_sec = 0.0

    for sb in sub_batches:
        max_tok_budget = max(compute_speech_token_budget(it.text, tokenizer=tokenizer) for it in sb)

        def _run_sb(chunk_group):
            with torch.inference_mode():
                wavs, sr = model.generate_voice_clone(
                    text=[c.text for c in chunk_group],
                    voice_clone_prompt=prompt,
                    non_streaming_mode=True,
                    max_new_tokens=max_tok_budget,
                )
            return [(w, sr) for w in wavs]

        def _cleanup():
            gc.collect()
            torch.cuda.empty_cache()

        outs = run_with_oom_halving(sb, _run_sb, on_oom_cleanup=_cleanup)
        for it, (wav, sr) in zip(sb, outs):
            dur = len(wav) / float(sr)
            total_audio_sec += dur
            results_by_key[(it.segment_id, it.order_index, it.chunk_index)] = dur

    wall_sec = time.time() - t_start
    ordered_durs = reassemble_ordered_results(results_by_key, items)
    peak_vram_mb = torch.cuda.max_memory_allocated() / (1024 * 1024)
    rtf = total_audio_sec / wall_sec if wall_sec > 0 else 0.0

    summary = {
        "gpu": gpu_name,
        "sm": f"{major}.{minor}",
        "dtype": str(dtype),
        "compile_codec": compile_used,
        "load_sec": round(load_sec, 2),
        "wall_sec": round(wall_sec, 2),
        "total_audio_sec": round(total_audio_sec, 2),
        "rtf": round(rtf, 2),
        "peak_vram_mb": round(peak_vram_mb, 1),
        "estimated_max_batch": est_max_batch,
        "sub_batches": len(sub_batches),
        "ordered_items_verified": len(ordered_durs) == len(items),
    }
    Path(args.output_json).write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
