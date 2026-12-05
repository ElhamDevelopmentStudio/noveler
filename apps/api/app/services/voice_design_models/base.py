"""Base abstractions and T4-safe Colab runner template for Voice Design models."""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class VoiceDesignModelInfo:
    """Metadata describing a zero-reference Voice Design model for API & UI."""

    id: str
    name: str
    hf_repo: str
    tagline: str
    sample_rate: int
    vram_gb: str
    languages: str
    license: str
    guidance_kind: str  # "sampling" | "cfg" | "diffusion_cfg"
    guidance_label: str
    inline_tags: list[str] = field(default_factory=list)
    is_default: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def render_t4_colab_script(
    *,
    job_id: str,
    model_info: VoiceDesignModelInfo,
    prompt: str,
    preview_text: str,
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
    """Render a self-contained, T4-16GB-safe Google Colab GPU worker script.

    Hardened against real-world Colab failures:
    - Turing sm_75 safe dtype (`torch.float16` on T4; `torch.bfloat16` on Ampere+ L4/A100)
    - Live stage reporting in R2 `receipt.json` (installing -> loading -> generating 1/3..3/3)
    - Per-seed isolation: if 1 variation fails (OOM/transient), remaining takes are preserved
    - NaN/Inf & empty-audio guard before peak normalization and PCM_16 WAV export
    - Optional HuggingFace token injection for gated/rate-limited HF Hub downloads
    """
    cfg_json = json.dumps(
        {
            "job_id": job_id,
            "model_id": model_info.id,
            "model_name": model_info.name,
            "hf_repo": model_info.hf_repo,
            "prompt": prompt,
            "preview_text": preview_text,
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

    return f'''# Novelova Standalone Voice Creation Studio Worker (Colab T4/L4 GPU)
# Job ID: {job_id}
# Adapter: {model_info.id} ({model_info.hf_repo})

import gc
import inspect
import io
import json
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
            if "torch==" in err_text or "torchaudio==" in err_text:
                subprocess.run(
                    [sys.executable, "-m", "pip", "install", "-q", "transformers", "accelerate", "einops", "safetensors", "huggingface_hub", "scipy"],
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
        write_receipt("running", variations, stage=f"Generating Voice {{idx + 1}} of {{total_seeds}}...")
        t0 = time.time()
        try:
            torch.manual_seed(int(seed))
            if torch.cuda.is_available():
                torch.cuda.manual_seed_all(int(seed))
            np.random.seed(int(seed) % (2**32 - 1))

{gen_block}

            audio_np = np.asarray(audio_np, dtype=np.float32).squeeze()
            if audio_np.ndim > 1:
                audio_np = audio_np[0]
            audio_np = np.nan_to_num(audio_np, nan=0.0, posinf=0.0, neginf=0.0)
            if audio_np.size < 400:
                raise RuntimeError("Model produced empty or truncated audio output.")
            peak = float(np.max(np.abs(audio_np)))
            if peak <= 1e-6:
                raise RuntimeError("Model produced silent audio output.")
            audio_np = audio_np * (0.89 / peak)

            buf = io.BytesIO()
            sf.write(buf, audio_np, int(sr), format="WAV", subtype="PCM_16")
            wav_bytes = buf.getvalue()
            dur_sec = round(len(audio_np) / float(sr), 2) if sr else 0.0

            r2_key = f"voices/studio_jobs/{{JOB_ID}}/var_{{idx}}.wav"
            s3.put_object(Bucket=R2_BUCKET, Key=r2_key, Body=wav_bytes, ContentType="audio/wav")
            variations.append({{
                "index": idx,
                "label": f"Voice {{idx + 1}}",
                "seed": int(seed),
                "storage_key": r2_key,
                "duration_seconds": dur_sec,
                "sample_rate": int(sr),
                "gen_seconds": round(time.time() - t0, 2),
            }})
            write_receipt("running", variations, stage=f"Uploaded Voice {{idx + 1}} of {{total_seeds}}")
        except Exception as seed_exc:
            seed_errors.append(f"Voice {{idx + 1}}: {{seed_exc}}")
            print(f"[WARN] Variation {{idx + 1}} failed: {{seed_exc}}")
        finally:
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
            gc.collect()

    if variations:
        warn_msg = "; ".join(seed_errors) if seed_errors else None
        write_receipt("complete", variations, error=warn_msg, stage="Complete")
        print(f"Done! Uploaded {{len(variations)}}/{{total_seeds}} variations for {{JOB_ID}} using {{MODEL_ID}}")
    else:
        err_summary = "; ".join(seed_errors) or "All 3 variations failed to synthesize."
        write_receipt("failed", variations, error=err_summary, stage="Failed")
        raise RuntimeError(err_summary)
except Exception as exc:
    if not variations:
        write_receipt("failed", variations, error=str(exc), stage="Failed")
    else:
        write_receipt("complete", variations, error=str(exc), stage="Complete (partial)")
    raise
'''


class VoiceDesignAdapter(ABC):
    """Protocol for pluggable zero-reference Voice Design models."""

    info: VoiceDesignModelInfo

    @abstractmethod
    def map_guidance(self, guidance_scale: float) -> dict[str, Any]:
        """Map normalized Guidance Scale [0.0..1.0] to honest model-native parameters."""

    @abstractmethod
    def build_colab_script(
        self,
        *,
        job_id: str,
        prompt: str,
        preview_text: str,
        sampling_params: dict[str, Any],
        seeds: list[int],
        r2_endpoint: str | None,
        r2_bucket: str | None,
        r2_access_key: str | None,
        r2_secret_key: str | None,
    ) -> str:
        """Build a T4-safe Google Colab worker script for 3 seed variations."""
