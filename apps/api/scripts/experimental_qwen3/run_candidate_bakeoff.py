#!/usr/bin/env python3
"""Colab / Kaggle Experimental Bake-Off Runner for Spec 5B (Candidate B -> C -> A vs Baseline).

Isolated R&D script — does NOT modify production workers.
Evaluates against the standardized 10-category, 100-line benchmark suite:
  0. Baseline: Existing Qwen3-TTS-12Hz-1.7B-Base zero-shot voice clone
  1. Candidate B (Test FIRST — zero training): Base speaker_encoder x-vector -> CustomVoice instruct_ids
  2. Candidate C (Test SECOND): Official QwenLM/Qwen3-TTS sft_12hz.py checkpoint (optional --sft-checkpoint)
  3. Candidate A (Test THIRD): Base + PEFT LoRA adapter + instruct_ids (optional --lora-adapter)

Usage on Colab (L4 / T4 / A100):
    python apps/api/scripts/experimental_qwen3/run_candidate_bakeoff.py \
        --ref-audio /content/ref.wav \
        --ref-text "Exact transcript of ref.wav" \
        --candidates baseline,candidate_b \
        --output-dir /content/qwen3_bakeoff_out
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from eval_core import (
    BenchmarkLine,
    CandidateMetrics,
    build_100_line_benchmark,
    evaluate_candidate_against_baseline,
)


def _compute_simple_wer(reference: str, hypothesis: str) -> float:
    import re

    ref_w = re.findall(r"[a-z0-9']+", reference.lower())
    hyp_w = re.findall(r"[a-z0-9']+", hypothesis.lower())
    if not ref_w:
        return 0.0
    # Levenshtein distance at word level
    m, n = len(ref_w), len(hyp_w)
    dp = list(range(n + 1))
    for i in range(1, m + 1):
        prev = dp[0]
        dp[0] = i
        for j in range(1, n + 1):
            cur = dp[j]
            cost = 0 if ref_w[i - 1] == hyp_w[j - 1] else 1
            dp[j] = min(dp[j] + 1, dp[j - 1] + 1, prev + cost)
            prev = cur
    return dp[n] / float(m)


def _extract_speaker_embedding(base_model: Any, wav_np: Any, sr: int, device: str, dtype: Any):
    import librosa
    import numpy as np
    import torch
    from qwen_tts.core.models.modeling_qwen3_tts import mel_spectrogram

    if sr != 24000:
        wav_np = librosa.resample(wav_np.astype(np.float32), orig_sr=sr, target_sr=24000)
    wav_t = torch.from_numpy(wav_np.astype(np.float32)).unsqueeze(0)
    with torch.no_grad():
        mels = (
            mel_spectrogram(
                wav_t,
                n_fft=1024,
                num_mels=128,
                sampling_rate=24000,
                hop_size=256,
                win_size=1024,
                fmin=0,
                fmax=12000,
            )
            .transpose(1, 2)
            .to(device)
            .to(dtype)
        )
        emb = base_model.model.speaker_encoder(mels).detach().float()
        return emb / (emb.norm(dim=-1, keepdim=True) + 1e-8)


def _run_suite_and_score(
    *,
    name: str,
    synth_fn,
    lines: list[BenchmarkLine],
    base_model: Any,
    ref_emb: Any,
    whisper_model: Any,
    out_dir: Path,
    device: str,
    dtype: Any,
) -> CandidateMetrics:
    import numpy as np
    import soundfile as sf
    import torch

    cand_dir = out_dir / name
    cand_dir.mkdir(parents=True, exist_ok=True)

    torch.cuda.reset_peak_memory_stats()
    t0 = time.time()
    total_audio_sec = 0.0
    sims: list[float] = []
    wers: list[float] = []
    short_ok = 0
    short_total = 0
    artifact_count = 0
    calm_rms: list[float] = []
    intense_rms: list[float] = []

    for line in lines:
        wav, sr = synth_fn(line)
        wav = np.asarray(wav, dtype=np.float32).flatten()
        dur = len(wav) / float(sr) if sr > 0 else 0.0
        total_audio_sec += dur
        wav_path = cand_dir / f"{line.id}.wav"
        sf.write(str(wav_path), wav, sr)

        # Audio hygiene / artifacts
        peak = float(np.max(np.abs(wav))) if len(wav) else 0.0
        rms = float(np.sqrt(np.mean(wav**2))) if len(wav) else 0.0
        rms_db = 20.0 * np.log10(max(rms, 1e-9))
        if peak >= 0.995 or rms_db < -45.0 or dur <= 0.05:
            artifact_count += 1

        if line.is_short_utterance:
            short_total += 1
            if 0.1 <= dur <= 2.5:
                short_ok += 1

        if line.category == "whispering_soft":
            calm_rms.append(rms)
        elif line.category == "anger_frustration":
            intense_rms.append(rms)

        # Speaker similarity
        emb = _extract_speaker_embedding(base_model, wav, sr, device, dtype)
        sims.append(float((emb * ref_emb).sum().item()))

        # Pronunciation WER via Whisper
        if whisper_model is not None:
            res = whisper_model.transcribe(str(wav_path), language="en", fp16=False)
            wers.append(_compute_simple_wer(line.text, res.get("text", "")))

    wall = time.time() - t0
    peak_vram_mb = torch.cuda.max_memory_allocated() / (1024 * 1024)
    prosody_sep = 0.0
    if calm_rms and intense_rms:
        prosody_sep = float(
            abs(np.mean(intense_rms) - np.mean(calm_rms)) / (np.mean(calm_rms) + 1e-6)
        )

    return CandidateMetrics(
        name=name,
        speaker_similarity=round(float(np.mean(sims)) if sims else 0.0, 4),
        whisper_wer=round(float(np.mean(wers)) if wers else 0.0, 4),
        short_utterance_eos_rate=round(short_ok / max(1, short_total), 4),
        prosody_separation_score=round(prosody_sep, 4),
        human_ab_win_rate=None,
        artifact_count=artifact_count,
        rtf=round(total_audio_sec / max(1e-6, wall), 2),
        peak_vram_mb=round(peak_vram_mb, 1),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Spec 5B Experimental Bake-Off Runner")
    parser.add_argument("--ref-audio", required=True)
    parser.add_argument("--ref-text", default="")
    parser.add_argument(
        "--candidates",
        default="baseline,candidate_b",
        help="Comma-separated: baseline,candidate_b,candidate_c,candidate_a",
    )
    parser.add_argument("--sft-checkpoint", default=None)
    parser.add_argument("--lora-adapter", default=None)
    parser.add_argument(
        "--limit-lines",
        type=int,
        default=100,
        help="Use 100 for full eval, or smaller for smoke test",
    )
    parser.add_argument("--output-dir", default="qwen3_bakeoff_out")
    args = parser.parse_args()

    import soundfile as sf
    import torch
    import whisper
    from qwen_tts import Qwen3TTSModel

    assert torch.cuda.is_available(), "CUDA GPU required"
    device = "cuda:0"
    major, _ = torch.cuda.get_device_capability(0)
    dtype = torch.bfloat16 if major >= 8 else torch.float16
    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    lines = build_100_line_benchmark()[: args.limit_lines]
    selected = [c.strip().lower() for c in args.candidates.split(",") if c.strip()]

    print(f"Loading Base model & Whisper tiny.en on {torch.cuda.get_device_name(0)} ({dtype})...")
    base_model = Qwen3TTSModel.from_pretrained(
        "Qwen/Qwen3-TTS-12Hz-1.7B-Base", device_map=device, dtype=dtype
    )
    whisper_model = whisper.load_model("tiny.en", device="cpu")

    ref_wav, ref_sr = sf.read(args.ref_audio, dtype="float32")
    if ref_wav.ndim > 1:
        ref_wav = ref_wav.mean(axis=1)
    ref_emb = _extract_speaker_embedding(base_model, ref_wav, ref_sr, device, dtype)

    results: dict[str, CandidateMetrics] = {}

    if "baseline" in selected:
        prompt = (
            base_model.create_voice_clone_prompt(ref_audio=args.ref_audio, ref_text=args.ref_text)
            if args.ref_text.strip()
            else base_model.create_voice_clone_prompt(
                ref_audio=args.ref_audio, x_vector_only_mode=True
            )
        )

        def _synth_base(line: BenchmarkLine):
            with torch.inference_mode():
                wavs, sr = base_model.generate_voice_clone(
                    text=line.text, voice_clone_prompt=prompt, non_streaming_mode=True
                )
            return wavs[0], sr

        results["baseline"] = _run_suite_and_score(
            name="baseline",
            synth_fn=_synth_base,
            lines=lines,
            base_model=base_model,
            ref_emb=ref_emb,
            whisper_model=whisper_model,
            out_dir=out_dir,
            device=device,
            dtype=dtype,
        )

    if "candidate_b" in selected:
        print("Testing Candidate B: Base x-vector -> CustomVoice instruct_ids (zero training)...")
        cv_model = Qwen3TTSModel.from_pretrained(
            "Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice", device_map=device, dtype=dtype
        )
        xvec = ref_emb.to(device=device, dtype=dtype).squeeze(0)

        def _synth_b(line: BenchmarkLine):
            text_ids = cv_model._tokenize_texts([cv_model._build_assistant_text(line.text)])
            inst_ids = [
                cv_model._tokenize_texts([cv_model._build_instruct_text(line.vocal_direction)])[0]
            ]
            v_prompt = {
                "ref_code": [None],
                "ref_spk_embedding": [xvec],
                "x_vector_only_mode": [True],
                "icl_mode": [False],
            }
            with torch.inference_mode():
                codes, _ = cv_model.model.generate(
                    input_ids=text_ids,
                    instruct_ids=inst_ids,
                    voice_clone_prompt=v_prompt,
                    languages=["English"],
                    non_streaming_mode=True,
                )
                wavs, sr = cv_model.model.speech_tokenizer.decode(
                    [{"audio_codes": c} for c in codes]
                )
            return wavs[0], sr

        results["candidate_b"] = _run_suite_and_score(
            name="candidate_b",
            synth_fn=_synth_b,
            lines=lines,
            base_model=base_model,
            ref_emb=ref_emb,
            whisper_model=whisper_model,
            out_dir=out_dir,
            device=device,
            dtype=dtype,
        )

    if "candidate_a" in selected and args.lora_adapter:
        from peft import PeftModel

        print(f"Testing Candidate A: Base + PEFT LoRA ({args.lora_adapter}) + instruct_ids...")
        base_model.model.talker = PeftModel.from_pretrained(
            base_model.model.talker, args.lora_adapter
        )
        base_model.model.talker.eval()
        lora_prompt = base_model.create_voice_clone_prompt(
            ref_audio=args.ref_audio,
            ref_text=args.ref_text or "Reference.",
            x_vector_only_mode=True,
        )

        def _synth_a(line: BenchmarkLine):
            inst = f"<|im_start|>user\n{line.vocal_direction}<|im_end|>\n"
            inst_ids = base_model._tokenize_texts([inst])
            with torch.inference_mode():
                wavs, sr = base_model.generate_voice_clone(
                    text=line.text,
                    voice_clone_prompt=lora_prompt,
                    instruct_ids=inst_ids,
                    non_streaming_mode=True,
                )
            return wavs[0], sr

        results["candidate_a"] = _run_suite_and_score(
            name="candidate_a",
            synth_fn=_synth_a,
            lines=lines,
            base_model=base_model,
            ref_emb=ref_emb,
            whisper_model=whisper_model,
            out_dir=out_dir,
            device=device,
            dtype=dtype,
        )

    scorecard: dict[str, Any] = {
        "metrics": {k: vars(v) for k, v in results.items()},
        "evaluations": {},
    }
    if "baseline" in results:
        for k, m in results.items():
            if k != "baseline":
                scorecard["evaluations"][k] = evaluate_candidate_against_baseline(
                    results["baseline"], m
                )

    (out_dir / "bakeoff_scorecard.json").write_text(
        json.dumps(scorecard, indent=2), encoding="utf-8"
    )
    print(json.dumps(scorecard, indent=2))


if __name__ == "__main__":
    main()
