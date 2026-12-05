"""Base abstractions and T4-safe Colab runner template for Speech-to-Text (ASR) models."""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True)
class SttModelInfo:
    """Metadata describing an open-weights ASR model for API & UI."""

    id: str
    name: str
    hf_repo: str
    tagline: str
    vram_gb: str
    languages: str
    supports_diarization: bool
    supports_word_timestamps: bool
    requires_hf_token: bool = False
    license: str = "Apache 2.0"
    is_default: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def render_t4_stt_colab_script(
    *,
    job_id: str,
    model_info: SttModelInfo,
    source_storage_key: str,
    language: str | None,
    diarize: bool,
    word_timestamps: bool,
    pip_packages: list[str],
    transcribe_code: str,
    r2_endpoint: str | None,
    r2_bucket: str | None,
    r2_access_key: str | None,
    r2_secret_key: str | None,
    hf_token: str | None = None,
    no_deps_packages: list[str] | None = None,
) -> str:
    """Render a self-contained, T4-16GB-safe Colab GPU worker script for Speech to Text.

    Handles:
    - Downloading any uploaded audio/video file from R2
    - Extracting clean 16 kHz mono PCM WAV via ffmpeg
    - Safe pip installation with `--no-deps` and `torch==` auto-fallback
    - Live stage updates in R2 `jobs/{job_id}/receipt.json`
    - Uploading structured transcript (`segments`, `words`, `speaker`, `detected_language`) to R2
    """
    cfg_json = json.dumps(
        {
            "job_id": job_id,
            "model_id": model_info.id,
            "model_name": model_info.name,
            "hf_repo": model_info.hf_repo,
            "source_storage_key": source_storage_key,
            "language": language,
            "diarize": bool(diarize),
            "word_timestamps": bool(word_timestamps),
        }
    )
    pip_literal = json.dumps(pip_packages)
    no_deps_literal = json.dumps(no_deps_packages or [])

    transcribe_block = "\n".join(
        f"    {line}" if line.strip() else "" for line in transcribe_code.strip().splitlines()
    )

    return f'''# Novelova Speech to Text Studio Worker (Colab T4/L4 GPU)
# Job ID: {job_id}
# Adapter: {model_info.id} ({model_info.hf_repo})

import gc
import json
import os
import subprocess
import sys
import time
import wave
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

s3 = boto3.client(
    "s3",
    endpoint_url=R2_ENDPOINT,
    aws_access_key_id=R2_ACCESS_KEY,
    aws_secret_access_key=R2_SECRET_KEY,
    region_name="auto",
)

def write_receipt(status, stage=None, error=None, extra=None):
    payload = {{
        "job_id": JOB_ID,
        "model_id": CFG["model_id"],
        "hf_repo": MODEL_ID,
        "status": status,
        "stage": stage,
        "error": error,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }}
    if extra:
        payload.update(extra)
    s3.put_object(
        Bucket=R2_BUCKET,
        Key=f"jobs/{{JOB_ID}}/receipt.json",
        Body=json.dumps(payload, indent=2).encode("utf-8"),
        ContentType="application/json",
    )

write_receipt("running", stage="Downloading media from storage...")

try:
    raw_ext = os.path.splitext(CFG["source_storage_key"])[1] or ".wav"
    raw_path = f"/tmp/{{JOB_ID}}_raw{{raw_ext}}"
    wav_path = f"/tmp/{{JOB_ID}}_16k.wav"

    s3.download_file(R2_BUCKET, CFG["source_storage_key"], raw_path)

    write_receipt("running", stage="Normalizing audio (16 kHz mono WAV)...")
    ff_res = subprocess.run(
        ["ffmpeg", "-y", "-i", raw_path, "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", wav_path],
        capture_output=True,
        text=True,
    )
    if ff_res.returncode != 0:
        err_tail = (ff_res.stderr or "").strip().splitlines()[-4:]
        raise RuntimeError(f"ffmpeg audio extraction failed: {{' | '.join(err_tail)}}")

    with wave.open(wav_path, "rb") as wf:
        duration_seconds = round(wf.getnframes() / float(wf.getframerate() or 16000), 2)

    write_receipt("running", stage=f"Installing {{MODEL_NAME}} dependencies...")
    extra_pkgs = [p for p in {pip_literal} if p not in ("boto3", "soundfile")]
    if extra_pkgs:
        res = subprocess.run(
            [sys.executable, "-m", "pip", "install", "-q"] + extra_pkgs,
            capture_output=True,
            text=True,
        )
        if res.returncode != 0:
            err_text = (res.stderr or res.stdout or "").strip()
            if "torch==" in err_text or "torchaudio==" in err_text:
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
    detected_language = CFG.get("language") or "en"
    segments = []

    write_receipt("running", stage=f"Transcribing with {{MODEL_NAME}}...")
    t0 = time.time()

{transcribe_block}

    # Normalize segment structure
    clean_segments = []
    for idx, seg in enumerate(segments):
        text = str(seg.get("text") or "").strip()
        if not text:
            continue
        clean_words = []
        for w in seg.get("words") or []:
            wt = str(w.get("word") or "").strip()
            if not wt:
                continue
            clean_words.append({{
                "word": wt,
                "start": round(float(w.get("start", seg.get("start", 0.0))), 3),
                "end": round(float(w.get("end", seg.get("end", 0.0))), 3),
                "score": round(float(w.get("score", 1.0)), 3) if w.get("score") is not None else 1.0,
            }})
        clean_segments.append({{
            "id": f"seg_{{idx}}",
            "speaker": str(seg.get("speaker") or "SPEAKER_00"),
            "start": round(float(seg.get("start", 0.0)), 3),
            "end": round(float(seg.get("end", 0.0)), 3),
            "text": text,
            "words": clean_words,
        }})

    full_text = " ".join(s["text"] for s in clean_segments).strip()
    transcript_payload = {{
        "job_id": JOB_ID,
        "model_id": CFG["model_id"],
        "detected_language": detected_language,
        "duration_seconds": duration_seconds,
        "gen_seconds": round(time.time() - t0, 2),
        "full_text": full_text,
        "segments": clean_segments,
    }}

    s3.put_object(
        Bucket=R2_BUCKET,
        Key=f"jobs/{{JOB_ID}}/transcript.json",
        Body=json.dumps(transcript_payload, ensure_ascii=False).encode("utf-8"),
        ContentType="application/json",
    )
    write_receipt(
        "complete",
        stage="Complete",
        extra={{
            "detected_language": detected_language,
            "duration_seconds": duration_seconds,
            "segment_count": len(clean_segments),
            "transcript_key": f"jobs/{{JOB_ID}}/transcript.json",
        }},
    )
    print(f"Done! Transcribed {{len(clean_segments)}} segments ({{duration_seconds}}s) for {{JOB_ID}}")
except Exception as exc:
    write_receipt("failed", stage="Failed", error=str(exc))
    raise
finally:
    gc.collect()
'''


class SttAdapter(ABC):
    """Protocol for pluggable T4-safe Speech-to-Text models."""

    info: SttModelInfo

    @abstractmethod
    def build_colab_script(
        self,
        *,
        job_id: str,
        source_storage_key: str,
        language: str | None,
        diarize: bool,
        word_timestamps: bool,
        r2_endpoint: str | None,
        r2_bucket: str | None,
        r2_access_key: str | None,
        r2_secret_key: str | None,
        hf_token: str | None = None,
    ) -> str:
        """Build a T4-safe Google Colab transcription worker script."""
