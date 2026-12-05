"""Base abstractions, equal-power seamless loop DSP, and T4-safe Colab runner for Text-to-SFX models."""

from __future__ import annotations

import json
import math
from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True)
class SfxModelInfo:
    """Metadata describing a Text-to-SFX model for API & UI."""

    id: str
    name: str
    hf_repo: str
    tagline: str
    sample_rate: int
    max_duration_seconds: float
    vram_gb: str
    channels: int  # 1 (mono) | 2 (stereo)
    license: str
    guidance_label: str
    requires_hf_token: bool = False
    is_default: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def apply_equal_power_loop_crossfade(
    samples: list[float],
    sample_rate: int,
    overlap_seconds: float | None = None,
) -> list[float]:
    """Pure-Python equal-power overlap-add seamless loop crossfade (mono float list).

    Blends the final `N` samples (`tail`) onto the opening `N` samples (`head`) using
    sin/cos equal-power curves (`sin^2 + cos^2 == 1`) so repeating playback has zero
    volume dip and zero click at the loop boundary.
    """
    n_total = len(samples)
    if n_total < max(400, int(sample_rate * 0.2)):
        return samples

    dur = n_total / float(sample_rate)
    ov_sec = overlap_seconds if overlap_seconds is not None else min(1.4, max(0.25, dur * 0.16))
    n_ov = min(n_total // 3, max(64, int(round(ov_sec * sample_rate))))
    body_len = n_total - n_ov
    if body_len <= n_ov:
        return samples

    out = list(samples[:body_len])
    for i in range(n_ov):
        angle = (math.pi * 0.5) * (i / float(max(1, n_ov - 1)))
        w_in = math.sin(angle)
        w_out = math.cos(angle)
        out[i] = samples[i] * w_in + samples[body_len + i] * w_out
    return out


def render_t4_sfx_colab_script(
    *,
    job_id: str,
    model_info: SfxModelInfo,
    prompt: str,
    duration_seconds: float,
    looping: bool,
    sampling_params: dict[str, Any],
    seeds: list[int],
    pip_packages: list[str],
    load_model_code: str,
    generate_variation_code: str,
    r2_endpoint: str | None,
    r2_bucket: str | None,
    r2_access_key: str | None,
    r2_secret_key: str | None,
    hf_token: str | None = None,
    no_deps_packages: list[str] | None = None,
) -> str:
    """Render a self-contained, T4-16GB-safe Google Colab GPU worker script for 3 SFX takes.

    Includes:
    - Live stage updates in R2 `receipt.json`
    - Automatic extra tail generation + equal-power overlap-add seamless looping when `looping=True`
    - Per-seed isolation (partial recovery if 1 variation OOMs)
    - NaN/Inf & silence guard + peak normalization to 0.90 + PCM_16 WAV export
    """
    overlap_sec = (
        round(min(1.5, max(0.35, duration_seconds * 0.18)), 2) if looping else 0.0
    )
    gen_duration = round(
        min(model_info.max_duration_seconds, duration_seconds + overlap_sec), 2
    )
    cfg_json = json.dumps(
        {
            "job_id": job_id,
            "model_id": model_info.id,
            "model_name": model_info.name,
            "hf_repo": model_info.hf_repo,
            "prompt": prompt,
            "target_duration": round(duration_seconds, 2),
            "gen_duration": gen_duration,
            "looping": looping,
            "overlap_seconds": overlap_sec,
            "sampling_params": sampling_params,
            "seeds": seeds,
        }
    )
    pip_list_literal = json.dumps(pip_packages)
    no_deps_literal = json.dumps(no_deps_packages or [])

    load_block = "\n".join(
        f"    {line}" if line.strip() else "" for line in load_model_code.strip().splitlines()
    )
    gen_block = "\n".join(
        f"            {line}" if line.strip() else ""
        for line in generate_variation_code.strip().splitlines()
    )

    return f'''# Novelova Standalone Sound Effects Studio Worker (Colab T4/L4 GPU)
# Job ID: {job_id}
# Adapter: {model_info.id} ({model_info.hf_repo})

import gc
import inspect
import io
import json
import math
import os
import subprocess
import sys
import time
from datetime import datetime, timezone

CFG = json.loads({cfg_json!r})
JOB_ID = CFG["job_id"]
MODEL_ID = CFG["hf_repo"]
MODEL_NAME = CFG["model_name"]
R2_ENDPOINT = "{r2_endpoint or ''}"
R2_BUCKET = "{r2_bucket or 'novelova'}"
R2_ACCESS_KEY = "{r2_access_key or ''}"
R2_SECRET_KEY = "{r2_secret_key or ''}"
HF_TOKEN = "{hf_token or ''}"

if HF_TOKEN:
    os.environ["HF_TOKEN"] = HF_TOKEN
    os.environ["HUGGING_FACE_HUB_TOKEN"] = HF_TOKEN

subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", "boto3", "soundfile"])

import boto3
import numpy as np
import soundfile as sf

s3 = boto3.client(
    "s3",
    endpoint_url=R2_ENDPOINT,
    aws_access_key_id=R2_ACCESS_KEY,
    aws_secret_access_key=R2_SECRET_KEY,
    region_name="auto",
)

def write_receipt(status, variations, error=None, stage=None):
    payload = {{
        "job_id": JOB_ID,
        "model_id": CFG["model_id"],
        "hf_repo": MODEL_ID,
        "status": status,
        "stage": stage,
        "variations": variations,
        "error": error,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }}
    s3.put_object(
        Bucket=R2_BUCKET,
        Key=f"jobs/{{JOB_ID}}/receipt.json",
        Body=json.dumps(payload, indent=2).encode("utf-8"),
        ContentType="application/json",
    )

def apply_seamless_loop_np(audio_arr, sr, overlap_sec):
    """Apply equal-power overlap-add crossfade (sin/cos) for gapless seamless looping."""
    arr = np.asarray(audio_arr, dtype=np.float32)
    is_stereo = arr.ndim == 2 and arr.shape[1] == 2
    n_samples = arr.shape[0]
    n_ov = min(n_samples // 3, max(128, int(round(overlap_sec * sr))))
    body_len = n_samples - n_ov
    if body_len <= n_ov or n_ov < 32:
        return arr
    t = np.linspace(0.0, math.pi * 0.5, n_ov, dtype=np.float32)
    w_in = np.sin(t)
    w_out = np.cos(t)
    if is_stereo:
        w_in = w_in[:, None]
        w_out = w_out[:, None]
    out = arr[:body_len].copy()
    out[:n_ov] = arr[:n_ov] * w_in + arr[body_len : body_len + n_ov] * w_out
    return out

variations = []
seed_errors = []
write_receipt("running", variations, stage=f"Installing {{MODEL_NAME}} dependencies...")

try:
    extra_pkgs = [p for p in {pip_list_literal} if p not in ("boto3", "soundfile")]
    if extra_pkgs:
        res = subprocess.run(
            [sys.executable, "-m", "pip", "install", "-q"] + extra_pkgs,
            capture_output=True,
            text=True,
        )
        if res.returncode != 0:
            err_text = (res.stderr or res.stdout or "").strip()
            # Fallback if a research package hard-pins an obsolete torch==2.x unavailable on Colab Python 3.12+
            if "torch==" in err_text or "torchaudio==" in err_text:
                subprocess.run(
                    [sys.executable, "-m", "pip", "install", "-q", "diffusers", "transformers", "accelerate", "einops", "safetensors", "huggingface_hub", "scipy"],
                    check=False,
                )
                res2 = subprocess.run(
                    [sys.executable, "-m", "pip", "install", "-q", "--no-deps"] + extra_pkgs,
                    capture_output=True,
                    text=True,
                )
                if res2.returncode != 0:
                    err_tail = (res2.stderr or res2.stdout or "").strip().splitlines()[-4:]
                    raise RuntimeError(f"pip install (--no-deps fallback) failed: {{' | '.join(err_tail)}}")
            else:
                err_tail = err_text.splitlines()[-4:]
                raise RuntimeError(f"pip install failed: {{' | '.join(err_tail)}}")

    no_deps_pkgs = {no_deps_literal}
    if no_deps_pkgs:
        res_nd = subprocess.run(
            [sys.executable, "-m", "pip", "install", "-q", "--no-deps"] + no_deps_pkgs,
            capture_output=True,
            text=True,
        )
        if res_nd.returncode != 0:
            err_tail = (res_nd.stderr or res_nd.stdout or "").strip().splitlines()[-4:]
            raise RuntimeError(f"pip install (--no-deps) failed: {{' | '.join(err_tail)}}")

    import torch

    is_ampere_plus = torch.cuda.is_available() and torch.cuda.get_device_capability(0)[0] >= 8
    dtype = torch.bfloat16 if is_ampere_plus else torch.float16
    sp = CFG["sampling_params"]

    write_receipt("running", variations, stage=f"Loading {{MODEL_NAME}} on GPU...")
{load_block}

    total_seeds = len(CFG["seeds"])
    for idx, seed in enumerate(CFG["seeds"]):
        write_receipt("running", variations, stage=f"Generating Take {{idx + 1}} of {{total_seeds}}...")
        t0 = time.time()
        try:
            torch.manual_seed(int(seed))
            if torch.cuda.is_available():
                torch.cuda.manual_seed_all(int(seed))
            np.random.seed(int(seed) % (2**32 - 1))

{gen_block}

            audio_np = np.asarray(audio_np, dtype=np.float32)
            # Normalize layout to (samples,) for mono or (samples, 2) for stereo
            if audio_np.ndim == 3:
                audio_np = audio_np[0]
            if audio_np.ndim == 2:
                if audio_np.shape[0] <= 2 and audio_np.shape[1] > 2:
                    audio_np = audio_np.T
                if audio_np.shape[1] == 1:
                    audio_np = audio_np[:, 0]
            audio_np = np.nan_to_num(audio_np, nan=0.0, posinf=0.0, neginf=0.0)
            if audio_np.shape[0] < 400:
                raise RuntimeError("Model produced empty or truncated audio.")
            peak = float(np.max(np.abs(audio_np)))
            if peak <= 1e-6:
                raise RuntimeError("Model produced silent audio.")

            if CFG["looping"] and CFG["overlap_seconds"] > 0:
                audio_np = apply_seamless_loop_np(audio_np, int(sr), float(CFG["overlap_seconds"]))
                peak = float(np.max(np.abs(audio_np))) or 1.0

            audio_np = audio_np * (0.90 / peak)

            buf = io.BytesIO()
            sf.write(buf, audio_np, int(sr), format="WAV", subtype="PCM_16")
            wav_bytes = buf.getvalue()
            dur_sec = round(audio_np.shape[0] / float(sr), 2) if sr else 0.0

            r2_key = f"sfx/studio_jobs/{{JOB_ID}}/var_{{idx}}.wav"
            s3.put_object(Bucket=R2_BUCKET, Key=r2_key, Body=wav_bytes, ContentType="audio/wav")
            variations.append({{
                "index": idx,
                "label": f"Take {{idx + 1}}",
                "seed": int(seed),
                "storage_key": r2_key,
                "duration_seconds": dur_sec,
                "sample_rate": int(sr),
                "is_looping": bool(CFG["looping"]),
                "gen_seconds": round(time.time() - t0, 2),
            }})
            write_receipt("running", variations, stage=f"Uploaded Take {{idx + 1}} of {{total_seeds}}")
        except Exception as seed_exc:
            seed_errors.append(f"Take {{idx + 1}}: {{seed_exc}}")
            print(f"[WARN] Take {{idx + 1}} failed: {{seed_exc}}")
        finally:
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
            gc.collect()

    if variations:
        warn_msg = "; ".join(seed_errors) if seed_errors else None
        write_receipt("complete", variations, error=warn_msg, stage="Complete")
        print(f"Done! Uploaded {{len(variations)}}/{{total_seeds}} takes for {{JOB_ID}} using {{MODEL_ID}}")
    else:
        err_summary = "; ".join(seed_errors) or "All 3 takes failed to synthesize."
        write_receipt("failed", variations, error=err_summary, stage="Failed")
        raise RuntimeError(err_summary)
except Exception as exc:
    if not variations:
        write_receipt("failed", variations, error=str(exc), stage="Failed")
    else:
        write_receipt("complete", variations, error=str(exc), stage="Complete (partial)")
    raise
'''


class SfxDesignAdapter(ABC):
    """Protocol for pluggable Text-to-SFX models."""

    info: SfxModelInfo

    @abstractmethod
    def map_prompt_influence(self, prompt_influence: float) -> dict[str, Any]:
        """Map Prompt Influence [0.0..1.0] to honest model-native CFG / sampling parameters."""

    @abstractmethod
    def build_colab_script(
        self,
        *,
        job_id: str,
        prompt: str,
        duration_seconds: float,
        looping: bool,
        sampling_params: dict[str, Any],
        seeds: list[int],
        r2_endpoint: str | None,
        r2_bucket: str | None,
        r2_access_key: str | None,
        r2_secret_key: str | None,
        hf_token: str | None = None,
    ) -> str:
        """Build a T4-safe Google Colab worker script for 3 SFX takes."""
