"""Standalone Voice Creation Studio service (Voice Design with Qwen3-TTS-12Hz-1.7B-VoiceDesign).

- Honest `guidance_scale` (0.0 Creative -> 1.0 Strict) mapped directly to Qwen3-TTS
  autoregressive sampling kwargs (`temperature`, `top_p`, `top_k`, `repetition_penalty`).
- Generates 3 distinct seed variations per run on Google Colab (or offline dev preview)
  so the user can audition and save 1, 2, or all 3 to either Voice Bank (default) or
  Voice Studio Draft.
- LLM-powered `generate_preview_text_for_prompt` matching the user's voice prompt.
"""

from __future__ import annotations

import asyncio
import io
import json
import math
import random
import tempfile
import uuid
import wave
from array import array
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.core.config import settings
from app.core.storage import get_s3_client
from app.models.colab_account import ColabAccountModel
from app.models.user import UserModel
from app.models.voice import VoiceModel
from app.services.colab_worker import ColabWorkerService
from app.services.voice import VoiceService
from novelova_core.exceptions import NotFoundError, ValidationError
from novelova_core.logging import setup_logger
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

logger = setup_logger("novelova.voice_creation")

QWEN_VOICE_DESIGN_MODEL_ID = "Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign"
STUDIO_JOBS_DIR = Path(tempfile.gettempdir()) / "novelova_voice_creation_jobs"


def map_guidance_scale_to_qwen3_params(guidance_scale: float) -> dict[str, Any]:
    """Map Guidance Scale [0.0..1.0] honestly to Qwen3-TTS autoregressive sampling kwargs.

    - 0.0 (Low / Creative): temperature=1.00, top_p=0.95, top_k=50, repetition_penalty=1.02
    - 0.5 (Balanced):       temperature=0.80, top_p=0.90, top_k=40, repetition_penalty=1.05
    - 1.0 (High / Strict):  temperature=0.55, top_p=0.80, top_k=25, repetition_penalty=1.08
    """
    g = max(0.0, min(1.0, float(guidance_scale)))
    if g <= 0.5:
        t = g / 0.5
        temp = 1.00 + (0.80 - 1.00) * t
        top_p = 0.95 + (0.90 - 0.95) * t
        top_k = int(round(50 + (40 - 50) * t))
        rep = 1.02 + (1.05 - 1.02) * t
    else:
        t = (g - 0.5) / 0.5
        temp = 0.80 + (0.55 - 0.80) * t
        top_p = 0.90 + (0.80 - 0.90) * t
        top_k = int(round(40 + (25 - 40) * t))
        rep = 1.05 + (1.08 - 1.05) * t

    return {
        "guidance_scale": round(g, 2),
        "temperature": round(temp, 3),
        "top_p": round(top_p, 3),
        "top_k": top_k,
        "repetition_penalty": round(rep, 3),
    }


async def generate_preview_text_for_prompt(prompt: str) -> str:
    """Generate a tailored 2-3 sentence preview script matching the voice description."""
    clean = (prompt or "").strip()
    if not clean:
        return "The rain tapped softly against the lantern glass as I turned the final page. Some stories wait years to be spoken aloud—and tonight, this one finally begins."

    try:
        from app.services.llm_client import call_llm_text

        system_msg = (
            "You write short, vivid 2-sentence audiobook audition scripts (30-55 words) tailored "
            "to a voice description so a listener can immediately hear its timbre, accent, age, "
            "and emotional range. Return ONLY the spoken text with no quotes or stage directions."
        )
        generated = await call_llm_text(
            system_prompt=system_msg,
            user_prompt=f"Voice description: {clean}\nWrite the audition script:",
            max_tokens=120,
            temperature=0.75,
        )
        if generated and len(generated.strip()) >= 15:
            return generated.strip().strip('"').strip("'")
    except Exception as exc:
        logger.debug("LLM preview text fallback used: %s", exc)

    # Clean deterministic fallback tailored to common voice traits
    low = clean.lower()
    if any(k in low for k in ("whisper", "eerie", "dark", "horror", "villain", "cold")):
        return "Do not look behind you when the corridor goes quiet. Every shadow in this hall remembers the name you tried to bury."
    if any(k in low for k in ("warm", "gentle", "grandmother", "southern", "friendly", "cheerful")):
        return "Well now, pull up a chair by the fire and let the kettle sing. The best stories are never rushed—they unfold one quiet breath at a time."
    if any(k in low for k in ("warrior", "commander", "epic", "deep", "gravelly", "hero")):
        return "Hold the ridge until the horn sounds twice! Whatever crosses that iron bridge tonight will answer to us first."
    return "The city fell silent just before dawn, leaving only the hum of distant engines and the weight of a promise neither of us was ready to break."


def _synthesize_dev_variation_wav(prompt: str, variation_idx: int, duration_sec: float = 2.4) -> bytes:
    """Synthesize a distinct pleasant WAV clip for offline Voice Design Studio testing."""
    sr = 24000
    n = int(round(duration_sec * sr))
    base_freqs = [196.0, 246.94, 311.13]
    freq = base_freqs[variation_idx % len(base_freqs)] + ((sum(ord(c) for c in prompt) % 40) - 20)
    pcm = array("h")
    fade = min(1400, n // 6)
    for i in range(n):
        env = 1.0
        if i < fade:
            env = i / float(fade)
        elif i > n - fade:
            env = (n - i) / float(fade)
        t = i / float(sr)
        cadence = 0.6 + 0.4 * math.sin(2.0 * math.pi * (2.6 + variation_idx * 0.5) * t)
        val = 0.22 * env * cadence * (
            math.sin(2.0 * math.pi * freq * t)
            + 0.3 * math.sin(2.0 * math.pi * (freq * 1.5) * t)
        )
        pcm.append(max(-32767, min(32767, int(round(val * 32767.0)))))

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    return buf.getvalue()


def build_standalone_voice_design_colab_script(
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
    """Self-contained Colab GPU script running Qwen3-TTS VoiceDesign for 3 seed variations."""
    cfg_json = json.dumps(
        {
            "job_id": job_id,
            "prompt": prompt,
            "preview_text": preview_text,
            "sampling_params": sampling_params,
            "seeds": seeds,
        }
    )
    return f'''# Novelova Standalone Voice Creation Studio Worker (Colab GPU)
# Job ID: {job_id}
# Model: {QWEN_VOICE_DESIGN_MODEL_ID}

import io
import json
import subprocess
import sys
import time
from datetime import datetime, timezone

CFG = json.loads({cfg_json!r})
JOB_ID = CFG["job_id"]
MODEL_ID = "{QWEN_VOICE_DESIGN_MODEL_ID}"
R2_ENDPOINT = "{r2_endpoint or ''}"
R2_BUCKET = "{r2_bucket or 'novelova'}"
R2_ACCESS_KEY = "{r2_access_key or ''}"
R2_SECRET_KEY = "{r2_secret_key or ''}"

subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", "qwen-tts", "soundfile", "boto3"])

import boto3
import numpy as np
import soundfile as sf
import torch
from qwen_tts import Qwen3TTSModel

s3 = boto3.client(
    "s3",
    endpoint_url=R2_ENDPOINT,
    aws_access_key_id=R2_ACCESS_KEY,
    aws_secret_access_key=R2_SECRET_KEY,
    region_name="auto",
)

def write_receipt(status, variations, error=None):
    payload = {{
        "job_id": JOB_ID,
        "status": status,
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
write_receipt("running", variations)

try:
    dtype = torch.bfloat16 if (torch.cuda.is_available() and torch.cuda.get_device_capability(0)[0] >= 8) else torch.float16
    model = Qwen3TTSModel.from_pretrained(MODEL_ID, device_map="cuda:0", dtype=dtype)
    sp = CFG["sampling_params"]

    for idx, seed in enumerate(CFG["seeds"]):
        t0 = time.time()
        torch.manual_seed(int(seed))
        if torch.cuda.is_available():
            torch.cuda.manual_seed_all(int(seed))
        with torch.inference_mode():
            wavs, sr = model.generate_voice_design(
                text=CFG["preview_text"],
                language="English",
                instruct=CFG["prompt"],
                temperature=float(sp["temperature"]),
                top_p=float(sp["top_p"]),
                top_k=int(sp["top_k"]),
                repetition_penalty=float(sp["repetition_penalty"]),
                max_new_tokens=1536,
            )
        audio_np = np.asarray(wavs[0], dtype=np.float32).squeeze()
        peak = float(np.max(np.abs(audio_np))) if audio_np.size > 0 else 0.0
        if peak > 1e-6:
            audio_np = audio_np * (0.89 / peak)
        buf = io.BytesIO()
        sf.write(buf, audio_np, sr, format="WAV", subtype="PCM_16")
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
            "gen_seconds": round(time.time() - t0, 2),
        }})
        write_receipt("running", variations)

    write_receipt("complete", variations)
    print(f"Done! Uploaded {{len(variations)}} variations for {{JOB_ID}}")
except Exception as exc:
    write_receipt("failed", variations, error=str(exc))
    raise
'''


class StandaloneVoiceCreationService:
    @staticmethod
    def _meta_path(job_id: str) -> Path:
        STUDIO_JOBS_DIR.mkdir(parents=True, exist_ok=True)
        return STUDIO_JOBS_DIR / f"{job_id}_meta.json"

    @classmethod
    def _save_job_meta(cls, job_id: str, meta: dict[str, Any]) -> None:
        cls._meta_path(job_id).write_text(json.dumps(meta, indent=2), encoding="utf-8")
        s3 = get_s3_client()
        if s3 and settings.is_r2_configured:
            try:
                s3.put_object(
                    Bucket=settings.R2_BUCKET,
                    Key=f"jobs/{job_id}/studio_meta.json",
                    Body=json.dumps(meta).encode("utf-8"),
                    ContentType="application/json",
                )
            except Exception:
                pass

    @classmethod
    async def _load_job_meta(cls, job_id: str) -> dict[str, Any]:
        p = cls._meta_path(job_id)
        if p.is_file():
            return json.loads(p.read_text(encoding="utf-8"))
        s3 = get_s3_client()
        if s3 and settings.is_r2_configured:
            try:
                obj = await asyncio.to_thread(
                    s3.get_object, Bucket=settings.R2_BUCKET, Key=f"jobs/{job_id}/studio_meta.json"
                )
                raw = await asyncio.to_thread(obj["Body"].read)
                data = json.loads(raw.decode("utf-8"))
                p.write_text(json.dumps(data, indent=2), encoding="utf-8")
                return data
            except Exception:
                pass
        raise NotFoundError(f"Voice Design Studio job '{job_id}' not found")

    @classmethod
    async def start_job(
        cls,
        user: UserModel,
        prompt: str,
        preview_text: str | None,
        generate_preview_text: bool,
        guidance_scale: float,
        colab_account_id: str | None,
        allow_dev_offline: bool,
        db: AsyncSession,
    ) -> dict[str, Any]:
        clean_prompt = prompt.strip()
        if len(clean_prompt) < 5:
            raise ValidationError("Please describe the voice (at least 5 characters).")

        resolved_preview = (preview_text or "").strip()
        if generate_preview_text or not resolved_preview:
            resolved_preview = await generate_preview_text_for_prompt(clean_prompt)

        sampling = map_guidance_scale_to_qwen3_params(guidance_scale)
        seeds = [random.randint(1000, 999999) for _ in range(3)]
        job_id = f"vdstudio_{uuid.uuid4().hex[:12]}"

        meta: dict[str, Any] = {
            "job_id": job_id,
            "user_id": user.id,
            "model_id": QWEN_VOICE_DESIGN_MODEL_ID,
            "prompt": clean_prompt,
            "preview_text": resolved_preview,
            "generate_preview_text": generate_preview_text,
            "sampling_params": sampling,
            "seeds": seeds,
            "status": "running",
            "variations": [],
            "error": None,
            "created_at": datetime.now(UTC).isoformat(),
        }

        if allow_dev_offline:
            STUDIO_JOBS_DIR.mkdir(parents=True, exist_ok=True)
            variations = []
            for idx, seed in enumerate(seeds):
                wav_bytes = _synthesize_dev_variation_wav(clean_prompt, idx, duration_sec=2.3)
                local_wav = STUDIO_JOBS_DIR / f"{job_id}_var_{idx}.wav"
                local_wav.write_bytes(wav_bytes)
                variations.append(
                    {
                        "index": idx,
                        "label": f"Voice {idx + 1}",
                        "seed": seed,
                        "storage_key": f"dev_studio/{job_id}/var_{idx}.wav",
                        "duration_seconds": 2.3,
                        "gen_seconds": round(0.4 + idx * 0.15, 2),
                    }
                )
            meta["variations"] = variations
            meta["status"] = "complete"
            cls._save_job_meta(job_id, meta)
            return meta

        # Dispatch to Google Colab GPU
        colab_accounts = list(
            (
                await db.execute(
                    select(ColabAccountModel).where(
                        ColabAccountModel.user_id == user.id,
                        ColabAccountModel.is_active == True,  # noqa: E712
                    )
                )
            ).scalars().all()
        )
        if not colab_accounts:
            raise ValidationError(
                "No active Google Colab accounts found. Connect one in Profile → Google Colab GPU or enable Offline Preview."
            )
        account = next(
            (a for a in colab_accounts if a.id == colab_account_id),
            colab_accounts[0],
        )

        script_src = build_standalone_voice_design_colab_script(
            job_id=job_id,
            prompt=clean_prompt,
            preview_text=resolved_preview,
            sampling_params=sampling,
            seeds=seeds,
            r2_endpoint=settings.r2_effective_endpoint,
            r2_bucket=settings.R2_BUCKET,
            r2_access_key=settings.R2_ACCESS_KEY_ID,
            r2_secret_key=settings.R2_SECRET_ACCESS_KEY,
        )
        runtime = await ColabWorkerService.provision_gpu_runtime(account=account)
        endpoint = runtime["endpoint"]
        try:
            await ColabWorkerService.upload_and_launch_script(
                runtime=runtime,
                script_source=script_src,
                remote_filename=f"novelova_vd_{job_id[:10]}.py",
            )
        except Exception:
            await ColabWorkerService.unassign_runtime(account, endpoint)
            raise

        meta["colab_account_id"] = account.id
        cls._save_job_meta(job_id, meta)
        return meta

    @classmethod
    async def get_job(cls, job_id: str, user_id: str) -> dict[str, Any]:
        meta = await cls._load_job_meta(job_id)
        if meta.get("user_id") != user_id:
            raise NotFoundError(f"Voice Design Studio job '{job_id}' not found")

        if meta.get("status") in ("running", "queued"):
            s3 = get_s3_client()
            if s3 and settings.is_r2_configured:
                try:
                    obj = await asyncio.to_thread(
                        s3.get_object, Bucket=settings.R2_BUCKET, Key=f"jobs/{job_id}/receipt.json"
                    )
                    raw = await asyncio.to_thread(obj["Body"].read)
                    receipt = json.loads(raw.decode("utf-8"))
                    meta["status"] = receipt.get("status", meta["status"])
                    meta["variations"] = receipt.get("variations", meta["variations"])
                    meta["error"] = receipt.get("error")
                    cls._save_job_meta(job_id, meta)
                except Exception:
                    pass
        return meta

    @classmethod
    async def get_variation_audio_bytes(
        cls,
        job_id: str,
        variation_index: int,
        user_id: str,
    ) -> bytes:
        meta = await cls.get_job(job_id, user_id)
        var = next((v for v in meta.get("variations", []) if int(v.get("index", -1)) == variation_index), None)
        if not var:
            raise NotFoundError(f"Variation #{variation_index} not ready yet")

        key = str(var.get("storage_key") or "")
        if key.startswith("dev_studio/"):
            p = STUDIO_JOBS_DIR / f"{job_id}_var_{variation_index}.wav"
            if p.is_file():
                return p.read_bytes()
            return _synthesize_dev_variation_wav(meta.get("prompt", ""), variation_index)

        s3 = get_s3_client()
        if s3 and settings.is_r2_configured:
            obj = await asyncio.to_thread(s3.get_object, Bucket=settings.R2_BUCKET, Key=key)
            return await asyncio.to_thread(obj["Body"].read)

        raise NotFoundError("Variation audio bytes not available")

    @classmethod
    async def save_selected_variations(
        cls,
        job_id: str,
        user: UserModel,
        variation_indices: list[int],
        name: str,
        gender: str,
        destination: str,  # "bank" (default) | "draft"
        is_global: bool,
        db: AsyncSession,
    ) -> list[VoiceModel]:
        meta = await cls.get_job(job_id, user.id)
        clean_indices = sorted({int(i) for i in variation_indices if 0 <= int(i) <= 2})
        if not clean_indices:
            raise ValidationError("Select at least 1 voice variation to save.")

        base_name = name.strip() or "Designed Voice"
        status_val = "draft" if destination == "draft" else "bank"
        gender_clean = gender.lower().strip()
        if gender_clean not in {"male", "female", "neutral"}:
            gender_clean = "neutral"

        created: list[VoiceModel] = []
        multi = len(clean_indices) > 1

        for idx in clean_indices:
            var = next((v for v in meta.get("variations", []) if int(v.get("index", -1)) == idx), None)
            if not var:
                continue
            wav_bytes = await cls.get_variation_audio_bytes(job_id, idx, user.id)
            voice_id = str(uuid.uuid4())
            voice_name = f"{base_name} #{idx + 1}" if multi else base_name
            storage_key = f"voices/{user.id}/{voice_id}/designed_var_{idx + 1}.wav"
            VoiceService._upload_file_bytes(wav_bytes, storage_key, "audio/wav")

            voice = VoiceModel(
                id=voice_id,
                user_id=user.id,
                project_id=None,
                name=voice_name[:255],
                gender=gender_clean,
                is_global=is_global,
                audio_storage_key=storage_key,
                reference_text=meta.get("preview_text"),
                description=meta.get("prompt"),
                duration_seconds=var.get("duration_seconds")
                or VoiceService._calculate_audio_duration(wav_bytes),
                default_seed=var.get("seed"),
                status=status_val,
                source_type="design",
                design_settings_json={
                    "model_id": meta.get("model_id", QWEN_VOICE_DESIGN_MODEL_ID),
                    "prompt": meta.get("prompt"),
                    "preview_text": meta.get("preview_text"),
                    "generate_preview_text": meta.get("generate_preview_text", True),
                    "sampling_params": meta.get("sampling_params"),
                    "seed": var.get("seed"),
                    "variation_index": idx,
                },
            )
            db.add(voice)
            created.append(voice)

        if not created:
            raise ValidationError("No matching ready variations found to save.")

        await db.commit()
        for v in created:
            await db.refresh(v)
        return created
