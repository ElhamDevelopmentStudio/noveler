"""Standalone Sound Effects Studio service (multi-model, DB-persistent, auto-drafting, seamless loops)."""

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
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from app.core.config import settings
from app.core.security import decrypt_secret
from app.core.storage import get_s3_client
from app.models.colab_account import ColabAccountModel
from app.models.sfx import SFXModel
from app.models.sfx_creation_job import SfxCreationJobModel
from app.models.user import UserModel
from app.services.colab_worker import ColabWorkerService
from app.services.sfx import SFXService
from app.services.sfx_design_models import (
    apply_equal_power_loop_crossfade,
    get_sfx_design_adapter,
)
from novelova_core.exceptions import NotFoundError, ValidationError
from novelova_core.logging import setup_logger
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

logger = setup_logger("novelova.sfx_creation")

STUDIO_SFX_JOBS_DIR = Path(tempfile.gettempdir()) / "novelova_sfx_creation_jobs"


def infer_auto_sfx_duration(prompt: str, looping: bool, max_duration: float = 30.0) -> float:
    """Infer an idiomatic duration when Duration is set to Auto."""
    low = (prompt or "").lower()
    if looping:
        return min(max_duration, 12.0)
    if any(
        k in low
        for k in (
            "ambience",
            "ambient",
            "atmosphere",
            "rain",
            "storm",
            "wind",
            "forest",
            "ocean",
            "waves",
            "tavern",
            "crowd",
            "city",
            "campfire",
            "fireplace",
            "drone",
            "hum",
        )
    ):
        return min(max_duration, 10.0)
    if any(
        k in low
        for k in (
            "footsteps",
            "walking",
            "running",
            "gallop",
            "engine",
            "clock",
            "heartbeat",
            "typing",
        )
    ):
        return min(max_duration, 6.0)
    if any(
        k in low
        for k in (
            "slam",
            "bang",
            "crash",
            "shatter",
            "glass",
            "sword",
            "clash",
            "gunshot",
            "explosion",
            "whoosh",
            "swoosh",
            "click",
            "snap",
            "knock",
            "bell",
            "chime",
            "impact",
            "punch",
            "thud",
        )
    ):
        return min(max_duration, 2.5)
    return min(max_duration, 5.0)


def infer_sfx_category(prompt: str, looping: bool) -> str:
    low = (prompt or "").lower()
    if looping or any(
        k in low
        for k in (
            "ambience",
            "ambient",
            "atmosphere",
            "rain",
            "wind",
            "forest",
            "ocean",
            "tavern",
            "crowd",
            "city",
            "night",
            "room tone",
            "soundscape",
        )
    ):
        return "atmosphere"
    return "foley"


async def sharpen_sfx_prompt_with_llm(prompt: str, looping: bool = False) -> dict[str, Any]:
    """Use Novelova's configured text-to-text LLM to sharpen a rough idea into a crisp SFX prompt."""
    clean = (prompt or "").strip()
    if len(clean) < 2:
        raise ValidationError("Enter a brief sound idea to sharpen.")

    suggested_cat = infer_sfx_category(clean, looping)
    suggested_dur = infer_auto_sfx_duration(clean, looping)

    try:
        from app.services.llm_client import call_llm_text

        loop_hint = (
            "The sound must be steady and continuous so it loops seamlessly with no sudden ending."
            if looping
            else "Include realistic attack, texture, acoustic space, and natural decay."
        )
        system_msg = (
            "You are a senior film Foley & sound design prompt engineer for AI text-to-audio models "
            "(TangoFlux, Stable Audio Open, AudioLDM 2). Rewrite the user's brief idea into ONE vivid, "
            "concise acoustic prompt (18-40 words) describing exact physical materials, mic proximity, "
            "environment acoustics, and sonic texture. End with 'no speech, no music' unless music was requested. "
            f"{loop_hint} Return ONLY the sharpened prompt text with no quotes or preamble."
        )
        sharpened = await call_llm_text(
            system_prompt=system_msg,
            user_prompt=f"Sound idea: {clean}\nSharpened SFX prompt:",
            max_tokens=110,
            temperature=0.65,
        )
        if sharpened and len(sharpened.strip()) >= 12:
            result_prompt = sharpened.strip().strip('"').strip("'")
            return {
                "sharpened_prompt": result_prompt,
                "suggested_duration": infer_auto_sfx_duration(result_prompt, looping),
                "suggested_category": infer_sfx_category(result_prompt, looping),
            }
    except Exception as exc:
        logger.debug("LLM SFX prompt sharpener fallback used: %s", exc)

    # Clean deterministic acoustic enrichment fallback
    suffix = (
        "steady continuous texture, consistent room tone, seamless ambience, clean studio recording, no speech, no music"
        if looping
        else "crisp close-mic Foley texture, natural acoustic decay, clean studio recording, no speech, no music"
    )
    return {
        "sharpened_prompt": f"{clean.rstrip('.')}, {suffix}.",
        "suggested_duration": suggested_dur,
        "suggested_category": suggested_cat,
    }


def _synthesize_dev_sfx_wav(
    prompt: str,
    variation_idx: int,
    duration_sec: float,
    looping: bool,
) -> bytes:
    """Synthesize a distinct textured WAV clip for offline SFX Studio testing."""
    sr = 24000
    dur = max(1.0, min(6.0, float(duration_sec)))
    n = int(round(dur * sr))
    rng = random.Random(hash((prompt, variation_idx)) & 0xFFFFFFFF)
    base_freq = [110.0, 165.0, 220.0][variation_idx % 3]

    samples: list[float] = []
    lp = 0.0
    for i in range(n):
        t = i / float(sr)
        noise = rng.uniform(-1.0, 1.0)
        lp = 0.88 * lp + 0.12 * noise
        if looping:
            env = 0.75 + 0.25 * math.sin(2.0 * math.pi * (1.0 / dur) * t)
        else:
            attack = min(1.0, t / 0.08)
            decay = math.exp(-t * (1.8 / max(1.0, dur)))
            env = attack * decay
        tone = 0.25 * math.sin(2.0 * math.pi * base_freq * t)
        samples.append(max(-0.95, min(0.95, env * (0.65 * lp + tone))))

    if looping:
        samples = apply_equal_power_loop_crossfade(samples, sr)

    pcm = array("h", (max(-32767, min(32767, int(round(s * 32767.0)))) for s in samples))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    return buf.getvalue()


class StandaloneSfxCreationService:
    @staticmethod
    def _default_draft_base_name(prompt: str) -> str:
        stop = {"a", "an", "the", "of", "in", "on", "with", "and", "or", "no"}
        words = [
            w
            for w in "".join(c if c.isalnum() or c == " " else " " for c in (prompt or "")).split()
            if len(w) > 1 and w.lower() not in stop
        ]
        if not words:
            return "Sound Effect"
        return " ".join(w.capitalize() for w in words[:4])[:60]

    @classmethod
    async def _read_variation_wav_bytes_raw(
        cls,
        job_id: str,
        prompt: str,
        duration_seconds: float,
        looping: bool,
        var: dict[str, Any],
    ) -> bytes:
        idx = int(var.get("index", 0))
        key = str(var.get("storage_key") or "")
        if key.startswith("dev_sfx_studio/"):
            p = STUDIO_SFX_JOBS_DIR / f"{job_id}_var_{idx}.wav"
            if p.is_file():
                return p.read_bytes()
            return _synthesize_dev_sfx_wav(prompt, idx, duration_seconds, looping)

        s3 = get_s3_client()
        if s3 and settings.is_r2_configured and key:
            obj = await asyncio.to_thread(s3.get_object, Bucket=settings.R2_BUCKET, Key=key)
            return await asyncio.to_thread(obj["Body"].read)

        raise NotFoundError("Sound effect take audio bytes not available")

    @classmethod
    async def _ensure_variations_auto_drafted(
        cls,
        job: SfxCreationJobModel,
        db: AsyncSession,
    ) -> bool:
        """Idempotently save all ready SFX takes as Studio Drafts (`sfx.status = 'draft'`)."""
        variations = [dict(v) for v in (job.variations_json or [])]
        if not variations:
            return False

        base_name = cls._default_draft_base_name(job.original_prompt or job.prompt)
        any_updated = False
        all_drafted = True

        for var in variations:
            if var.get("draft_sfx_id"):
                continue
            idx = int(var.get("index", 0))
            try:
                wav_bytes = await cls._read_variation_wav_bytes_raw(
                    job.id, job.prompt, job.duration_seconds, job.looping, var
                )
            except Exception as exc:
                logger.warning(
                    "Could not read WAV for auto-drafting SFX job %s var %s: %s", job.id, idx, exc
                )
                all_drafted = False
                continue

            sfx_id = str(uuid.uuid4())
            sfx_name = f"{base_name} #{idx + 1}"[:255]
            storage_key = f"sfx/{job.user_id}/{sfx_id}/designed_take_{idx + 1}.wav"
            SFXService._upload_file_bytes(wav_bytes, storage_key, "audio/wav")

            item = SFXModel(
                id=sfx_id,
                user_id=job.user_id,
                project_id=None,
                name=sfx_name,
                category=job.category if job.category in ("foley", "atmosphere") else "foley",
                is_global=True,
                audio_storage_key=storage_key,
                duration_seconds=var.get("duration_seconds")
                or SFXService._calculate_audio_duration(wav_bytes),
                default_volume=1.0,
                triggers=[],
                status="draft",
                is_favorite=False,
                is_looping=bool(job.looping),
                source_type="design",
                prompt=job.prompt,
                design_settings_json={
                    "job_id": job.id,
                    "model_id": job.model_id,
                    "model_name": job.model_name,
                    "hf_repo": job.hf_repo,
                    "prompt": job.prompt,
                    "original_prompt": job.original_prompt,
                    "duration_seconds": job.duration_seconds,
                    "duration_auto": job.duration_auto,
                    "looping": job.looping,
                    "prompt_influence": job.prompt_influence,
                    "sampling_params": {
                        k: v
                        for k, v in (job.sampling_params_json or {}).items()
                        if not str(k).startswith("_")
                    },
                    "seed": var.get("seed"),
                    "variation_index": idx,
                    "auto_drafted": True,
                },
            )
            db.add(item)
            var["draft_sfx_id"] = sfx_id
            var["is_favorite"] = False
            any_updated = True

        if any_updated or (all_drafted and not job.auto_drafted):
            job.variations_json = variations
            job.auto_drafted = all_drafted
            return True
        return False

    @classmethod
    async def _sync_job_from_r2_and_auto_draft(
        cls,
        job: SfxCreationJobModel,
        db: AsyncSession,
    ) -> SfxCreationJobModel:
        changed = False

        if job.status in ("running", "queued"):
            s3 = get_s3_client()
            if s3 and settings.is_r2_configured:
                try:
                    obj = await asyncio.to_thread(
                        s3.get_object, Bucket=settings.R2_BUCKET, Key=f"jobs/{job.id}/receipt.json"
                    )
                    raw = await asyncio.to_thread(obj["Body"].read)
                    receipt = json.loads(raw.decode("utf-8"))

                    new_status = receipt.get("status", job.status)
                    new_error = receipt.get("error")
                    new_stage = receipt.get("stage")
                    incoming_vars = receipt.get("variations") or []

                    existing_by_idx = {
                        int(v.get("index", -1)): v for v in (job.variations_json or [])
                    }
                    merged_vars: list[dict[str, Any]] = []
                    for iv in incoming_vars:
                        idx = int(iv.get("index", -1))
                        prev = existing_by_idx.get(idx, {})
                        merged = dict(iv)
                        if prev.get("draft_sfx_id"):
                            merged["draft_sfx_id"] = prev["draft_sfx_id"]
                        if "is_favorite" in prev:
                            merged["is_favorite"] = prev["is_favorite"]
                        merged_vars.append(merged)

                    sp_cur = dict(job.sampling_params_json or {})
                    stage_changed = bool(new_stage and sp_cur.get("_stage") != new_stage)
                    if stage_changed:
                        sp_cur["_stage"] = new_stage
                        job.sampling_params_json = sp_cur

                    if (
                        new_status != job.status
                        or new_error != job.error_message
                        or stage_changed
                        or len(merged_vars) != len(job.variations_json or [])
                    ):
                        job.status = new_status
                        job.error_message = new_error
                        job.variations_json = merged_vars
                        changed = True
                except Exception:
                    pass

            # Stale-job watchdog (15 min)
            ref_time = job.updated_at or job.created_at
            if ref_time is not None:
                if ref_time.tzinfo is None:
                    ref_time = ref_time.replace(tzinfo=UTC)
                if job.status in ("running", "queued") and (
                    datetime.now(UTC) - ref_time > timedelta(minutes=15)
                ):
                    job.status = "failed"
                    job.error_message = (
                        "Colab runtime timed out or was preempted before finishing. Please retry."
                    )
                    sp_to = dict(job.sampling_params_json or {})
                    sp_to["_stage"] = "Timed out"
                    job.sampling_params_json = sp_to
                    changed = True

        # Unequivocally auto-draft completed or partial takes
        if (
            job.status in ("complete", "failed")
            and not job.auto_drafted
            and (job.variations_json or [])
        ):
            if await cls._ensure_variations_auto_drafted(job, db):
                changed = True

        # Release Colab runtime on completion/failure
        sp = dict(job.sampling_params_json or {})
        colab_ep = sp.get("_colab_endpoint")
        if (
            job.status in ("complete", "failed")
            and colab_ep
            and not sp.get("_colab_unassigned")
            and job.colab_account_id
        ):
            account = (
                await db.execute(
                    select(ColabAccountModel).where(ColabAccountModel.id == job.colab_account_id)
                )
            ).scalar_one_or_none()
            if account:
                await ColabWorkerService.unassign_runtime(account, str(colab_ep))
            sp["_colab_unassigned"] = True
            job.sampling_params_json = sp
            changed = True

        if changed:
            await db.commit()
            await db.refresh(job)

        return job

    @classmethod
    async def start_job(
        cls,
        *,
        user: UserModel,
        prompt: str,
        original_prompt: str | None,
        model_id: str | None,
        duration_seconds: float | None,
        duration_auto: bool,
        looping: bool,
        prompt_influence: float,
        category: str | None,
        colab_account_id: str | None,
        allow_dev_offline: bool,
        db: AsyncSession,
    ) -> dict[str, Any]:
        clean_prompt = (prompt or "").strip()
        if len(clean_prompt) < 3:
            raise ValidationError(
                "Describe the sound effect you want to generate (at least 3 characters)."
            )

        adapter = get_sfx_design_adapter(model_id)
        resolved_dur = (
            infer_auto_sfx_duration(clean_prompt, looping, adapter.info.max_duration_seconds)
            if (duration_auto or duration_seconds is None)
            else max(0.5, min(adapter.info.max_duration_seconds, float(duration_seconds)))
        )
        resolved_cat = (
            category.lower().strip()
            if category and category.lower().strip() in ("foley", "atmosphere")
            else infer_sfx_category(clean_prompt, looping)
        )
        sampling = adapter.map_prompt_influence(prompt_influence)
        seeds = [random.randint(1000, 999999) for _ in range(3)]
        job_id = f"sfxstudio_{uuid.uuid4().hex[:12]}"

        job = SfxCreationJobModel(
            id=job_id,
            user_id=user.id,
            model_id=adapter.info.id,
            model_name=adapter.info.name,
            hf_repo=adapter.info.hf_repo,
            prompt=clean_prompt,
            original_prompt=(original_prompt or "").strip() or None,
            category=resolved_cat,
            duration_seconds=round(resolved_dur, 2),
            duration_auto=bool(duration_auto),
            looping=bool(looping),
            prompt_influence=round(max(0.0, min(1.0, float(prompt_influence))), 2),
            sampling_params_json=sampling,
            seeds_json=seeds,
            status="running",
            variations_json=[],
            auto_drafted=False,
        )

        if allow_dev_offline:
            STUDIO_SFX_JOBS_DIR.mkdir(parents=True, exist_ok=True)
            variations = []
            for idx, seed in enumerate(seeds):
                wav_bytes = _synthesize_dev_sfx_wav(clean_prompt, idx, resolved_dur, looping)
                local_wav = STUDIO_SFX_JOBS_DIR / f"{job_id}_var_{idx}.wav"
                local_wav.write_bytes(wav_bytes)
                variations.append(
                    {
                        "index": idx,
                        "label": f"Take {idx + 1}",
                        "seed": seed,
                        "storage_key": f"dev_sfx_studio/{job_id}/var_{idx}.wav",
                        "duration_seconds": SFXService._calculate_audio_duration(wav_bytes)
                        or round(resolved_dur, 2),
                        "sample_rate": adapter.info.sample_rate,
                        "is_looping": bool(looping),
                        "gen_seconds": round(0.35 + idx * 0.12, 2),
                    }
                )
            job.variations_json = variations
            job.status = "complete"
            db.add(job)
            await db.flush()
            await cls._ensure_variations_auto_drafted(job, db)
            await db.commit()
            await db.refresh(job)
            return job.to_payload()

        # Dispatch to Google Colab GPU with account pool failover
        colab_accounts = list(
            (
                await db.execute(
                    select(ColabAccountModel).where(
                        ColabAccountModel.user_id == user.id,
                        ColabAccountModel.is_active == True,  # noqa: E712
                    )
                )
            )
            .scalars()
            .all()
        )
        if not colab_accounts:
            raise ValidationError(
                "No active Google Colab accounts found. Connect one in Profile → Google Colab GPU or enable Offline Preview."
            )

        candidates = (
            [a for a in colab_accounts if a.id == colab_account_id] or colab_accounts[:1]
            if colab_account_id
            else colab_accounts
        )

        hf_token: str | None = None
        if getattr(user, "hf_token_encrypted", None):
            try:
                hf_token = decrypt_secret(user.hf_token_encrypted)
            except Exception:
                hf_token = None
        if adapter.info.requires_hf_token and not hf_token:
            raise ValidationError(
                f"{adapter.info.name} requires a Hugging Face access token. "
                "Add your HF token in Profile → Developer Settings or switch to TangoFlux / AudioLDM 2."
            )

        script_src = adapter.build_colab_script(
            job_id=job_id,
            prompt=clean_prompt,
            duration_seconds=resolved_dur,
            looping=looping,
            sampling_params=sampling,
            seeds=seeds,
            r2_endpoint=settings.r2_effective_endpoint,
            r2_bucket=settings.R2_BUCKET,
            r2_access_key=settings.R2_ACCESS_KEY_ID,
            r2_secret_key=settings.R2_SECRET_ACCESS_KEY,
            hf_token=hf_token,
        )

        chosen_account: ColabAccountModel | None = None
        chosen_endpoint: str | None = None
        last_err: Exception | None = None
        for acct in candidates:
            try:
                runtime = await ColabWorkerService.provision_gpu_runtime(account=acct)
                endpoint = runtime["endpoint"]
                try:
                    await ColabWorkerService.upload_and_launch_script(
                        runtime=runtime,
                        script_source=script_src,
                        remote_filename=f"novelova_sfx_{job_id[:10]}.py",
                    )
                except Exception:
                    await ColabWorkerService.unassign_runtime(acct, endpoint)
                    raise
                chosen_account = acct
                chosen_endpoint = endpoint
                break
            except Exception as exc:
                last_err = exc
                logger.warning("SFX Colab dispatch failed on '%s': %s", acct.label, exc)

        if not chosen_account or not chosen_endpoint:
            raise last_err or ValidationError("Failed to provision a Google Colab GPU runtime.")

        job.colab_account_id = chosen_account.id
        job.sampling_params_json = {**sampling, "_colab_endpoint": chosen_endpoint}
        db.add(job)
        await db.commit()
        await db.refresh(job)
        return job.to_payload()

    @classmethod
    async def _get_job_row(cls, job_id: str, user_id: str, db: AsyncSession) -> SfxCreationJobModel:
        stmt = select(SfxCreationJobModel).where(
            SfxCreationJobModel.id == job_id,
            SfxCreationJobModel.user_id == user_id,
        )
        job = (await db.execute(stmt)).scalar_one_or_none()
        if not job:
            raise NotFoundError(f"SFX Studio job '{job_id}' not found")
        return job

    @classmethod
    async def list_jobs(
        cls, user_id: str, db: AsyncSession, limit: int = 15
    ) -> list[dict[str, Any]]:
        stmt = (
            select(SfxCreationJobModel)
            .where(SfxCreationJobModel.user_id == user_id)
            .order_by(SfxCreationJobModel.created_at.desc())
            .limit(max(1, min(50, limit)))
        )
        jobs = list((await db.execute(stmt)).scalars().all())
        synced = 0
        for job in jobs:
            if (
                job.status in ("running", "queued")
                or (job.status == "complete" and not job.auto_drafted)
            ) and synced < 5:
                await cls._sync_job_from_r2_and_auto_draft(job, db)
                synced += 1
        return [j.to_payload() for j in jobs]

    @classmethod
    async def get_job(cls, job_id: str, user_id: str, db: AsyncSession) -> dict[str, Any]:
        job = await cls._get_job_row(job_id, user_id, db)
        await cls._sync_job_from_r2_and_auto_draft(job, db)
        return job.to_payload()

    @classmethod
    async def cancel_job(cls, job_id: str, user_id: str, db: AsyncSession) -> dict[str, Any]:
        job = await cls._get_job_row(job_id, user_id, db)
        if job.status in ("running", "queued"):
            job.status = "failed"
            job.error_message = "Cancelled by user."
            sp = dict(job.sampling_params_json or {})
            sp["_stage"] = "Cancelled"
            colab_ep = sp.get("_colab_endpoint")
            if colab_ep and not sp.get("_colab_unassigned") and job.colab_account_id:
                account = (
                    await db.execute(
                        select(ColabAccountModel).where(
                            ColabAccountModel.id == job.colab_account_id
                        )
                    )
                ).scalar_one_or_none()
                if account:
                    await ColabWorkerService.unassign_runtime(account, str(colab_ep))
                sp["_colab_unassigned"] = True
            job.sampling_params_json = sp
            if job.variations_json and not job.auto_drafted:
                await cls._ensure_variations_auto_drafted(job, db)
            await db.commit()
            await db.refresh(job)
        return job.to_payload()

    @classmethod
    async def get_variation_audio_bytes(
        cls,
        job_id: str,
        variation_index: int,
        user_id: str,
        db: AsyncSession,
    ) -> bytes:
        job = await cls._get_job_row(job_id, user_id, db)
        await cls._sync_job_from_r2_and_auto_draft(job, db)
        var = next(
            (v for v in (job.variations_json or []) if int(v.get("index", -1)) == variation_index),
            None,
        )
        if not var:
            raise NotFoundError(f"SFX take #{variation_index} not ready yet")
        return await cls._read_variation_wav_bytes_raw(
            job.id, job.prompt, job.duration_seconds, job.looping, var
        )

    @classmethod
    async def save_selected_variations(
        cls,
        *,
        job_id: str,
        user: UserModel,
        variation_indices: list[int],
        name: str,
        category: str,
        destination: str,  # "bank" (default) | "draft"
        is_global: bool,
        db: AsyncSession,
    ) -> list[SFXModel]:
        job = await cls._get_job_row(job_id, user.id, db)
        await cls._sync_job_from_r2_and_auto_draft(job, db)

        clean_indices = sorted({int(i) for i in variation_indices if 0 <= int(i) <= 2})
        if not clean_indices:
            raise ValidationError("Select at least 1 sound take to save.")

        base_name = name.strip() or cls._default_draft_base_name(job.prompt)
        status_val = "draft" if destination == "draft" else "bank"
        cat_clean = category.lower().strip()
        if cat_clean not in ("foley", "atmosphere"):
            cat_clean = job.category

        variations = [dict(v) for v in (job.variations_json or [])]
        saved_items: list[SFXModel] = []
        multi = len(clean_indices) > 1

        for idx in clean_indices:
            var = next((v for v in variations if int(v.get("index", -1)) == idx), None)
            if not var:
                continue

            sfx_name = f"{base_name} #{idx + 1}" if multi else base_name
            existing_id = var.get("draft_sfx_id")
            existing_item: SFXModel | None = None
            if existing_id:
                existing_item = (
                    await db.execute(
                        select(SFXModel).where(
                            SFXModel.id == existing_id,
                            SFXModel.user_id == user.id,
                        )
                    )
                ).scalar_one_or_none()

            if existing_item is not None:
                existing_item.name = sfx_name[:255]
                existing_item.category = cat_clean
                existing_item.is_global = is_global
                existing_item.status = status_val
                saved_items.append(existing_item)
                continue

            wav_bytes = await cls._read_variation_wav_bytes_raw(
                job.id, job.prompt, job.duration_seconds, job.looping, var
            )
            sfx_id = str(uuid.uuid4())
            storage_key = f"sfx/{user.id}/{sfx_id}/designed_take_{idx + 1}.wav"
            SFXService._upload_file_bytes(wav_bytes, storage_key, "audio/wav")

            item = SFXModel(
                id=sfx_id,
                user_id=user.id,
                project_id=None,
                name=sfx_name[:255],
                category=cat_clean,
                is_global=is_global,
                audio_storage_key=storage_key,
                duration_seconds=var.get("duration_seconds")
                or SFXService._calculate_audio_duration(wav_bytes),
                default_volume=1.0,
                triggers=[],
                status=status_val,
                is_favorite=False,
                is_looping=bool(job.looping),
                source_type="design",
                prompt=job.prompt,
                design_settings_json={
                    "job_id": job.id,
                    "model_id": job.model_id,
                    "model_name": job.model_name,
                    "hf_repo": job.hf_repo,
                    "prompt": job.prompt,
                    "original_prompt": job.original_prompt,
                    "duration_seconds": job.duration_seconds,
                    "duration_auto": job.duration_auto,
                    "looping": job.looping,
                    "prompt_influence": job.prompt_influence,
                    "seed": var.get("seed"),
                    "variation_index": idx,
                },
            )
            db.add(item)
            var["draft_sfx_id"] = sfx_id
            saved_items.append(item)

        if not saved_items:
            raise ValidationError("No matching ready takes found to save.")

        job.variations_json = variations
        await db.commit()
        for item in saved_items:
            await db.refresh(item)
        return saved_items

    @classmethod
    async def sweep_in_flight_jobs(cls) -> int:
        """Background sweep: sync running Colab SFX jobs & auto-draft completions."""
        from app.db.session import get_session_factory

        factory = get_session_factory()
        processed = 0
        async with factory() as db:
            stmt = (
                select(SfxCreationJobModel)
                .where(
                    or_(
                        SfxCreationJobModel.status.in_(("running", "queued")),
                        (SfxCreationJobModel.status == "complete")
                        & (SfxCreationJobModel.auto_drafted == False),  # noqa: E712
                    )
                )
                .order_by(SfxCreationJobModel.created_at.desc())
                .limit(25)
            )
            jobs = list((await db.execute(stmt)).scalars().all())
            for job in jobs:
                try:
                    await cls._sync_job_from_r2_and_auto_draft(job, db)
                    processed += 1
                except Exception as exc:
                    logger.warning("Background SFX creation sync failed for %s: %s", job.id, exc)
        return processed
