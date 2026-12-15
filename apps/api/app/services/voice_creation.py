"""Standalone Voice Creation Studio service (multi-model, DB-persistent, auto-drafting).

- Supports 8 T4-safe zero-reference Voice Design models via `voice_design_models`.
- Persists every job in `voice_creation_jobs` so page refreshes or server restarts
  never lose in-flight or completed generations.
- Automatically and idempotently saves every generated variation into Voice Studio
  Drafts (`voices.status = 'draft'`) the moment it finishes (via API poll OR
  background APScheduler sweep), so un-auditioned / unassigned generations NEVER
  disappear. Promoting to Voice Bank updates the existing draft in place without
  creating duplicates.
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
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from app.core.config import settings
from app.core.storage import get_s3_client
from app.models.colab_account import ColabAccountModel
from app.models.user import UserModel
from app.models.voice import VoiceModel
from app.models.voice_creation_job import VoiceCreationJobModel
from app.services.colab_worker import ColabWorkerService
from app.services.voice import VoiceService
from app.services.voice_design_models import (
    DEFAULT_VOICE_DESIGN_MODEL_ID,
    get_voice_design_adapter,
)
from novelova_core.exceptions import NotFoundError, ValidationError
from novelova_core.logging import setup_logger
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

logger = setup_logger("novelova.voice_creation")

QWEN_VOICE_DESIGN_MODEL_ID = "Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign"
STUDIO_JOBS_DIR = Path(tempfile.gettempdir()) / "novelova_voice_creation_jobs"


def map_guidance_scale_to_qwen3_params(guidance_scale: float) -> dict[str, Any]:
    """Map Guidance Scale [0.0..1.0] honestly to Qwen3-TTS autoregressive sampling kwargs."""
    return get_voice_design_adapter(DEFAULT_VOICE_DESIGN_MODEL_ID).map_guidance(guidance_scale)


def _infer_gender_from_prompt(prompt: str) -> str:
    low = (prompt or "").lower()
    female_hits = sum(
        1
        for k in ("female", "woman", "girl", "lady", "mother", "grandmother", "she ", "soprano")
        if k in low
    )
    male_hits = sum(
        1
        for k in ("male", "man", "boy", "gentleman", "father", "grandfather", "he ", "baritone")
        if k in low
    )
    if female_hits > male_hits:
        return "female"
    if male_hits > female_hits:
        return "male"
    return "neutral"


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

    low = clean.lower()
    if any(k in low for k in ("whisper", "eerie", "dark", "horror", "villain", "cold")):
        return "Do not look behind you when the corridor goes quiet. Every shadow in this hall remembers the name you tried to bury."
    if any(k in low for k in ("warm", "gentle", "grandmother", "southern", "friendly", "cheerful")):
        return "Well now, pull up a chair by the fire and let the kettle sing. The best stories are never rushed—they unfold one quiet breath at a time."
    if any(k in low for k in ("warrior", "commander", "epic", "deep", "gravelly", "hero")):
        return "Hold the ridge until the horn sounds twice! Whatever crosses that iron bridge tonight will answer to us first."
    return "The city fell silent just before dawn, leaving only the hum of distant engines and the weight of a promise neither of us was ready to break."


def _synthesize_dev_variation_wav(
    prompt: str, variation_idx: int, duration_sec: float = 2.4
) -> bytes:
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
        val = (
            0.22
            * env
            * cadence
            * (
                math.sin(2.0 * math.pi * freq * t)
                + 0.3 * math.sin(2.0 * math.pi * (freq * 1.5) * t)
            )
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
    model_id: str | None = None,
) -> str:
    """Self-contained Colab GPU script running the selected Voice Design model for 3 seed variations."""
    adapter = get_voice_design_adapter(model_id)
    return adapter.build_colab_script(
        job_id=job_id,
        prompt=prompt,
        preview_text=preview_text,
        sampling_params=sampling_params,
        seeds=seeds,
        r2_endpoint=r2_endpoint,
        r2_bucket=r2_bucket,
        r2_access_key=r2_access_key,
        r2_secret_key=r2_secret_key,
    )


class StandaloneVoiceCreationService:
    @staticmethod
    def _default_draft_base_name(prompt: str, model_name: str | None) -> str:
        snippet = (prompt or "").strip().split(".")[0].split(",")[0].strip()
        if len(snippet) > 42:
            snippet = snippet[:42].rsplit(" ", 1)[0].strip()
        return snippet or (model_name or "Designed Voice")

    @classmethod
    async def _read_variation_wav_bytes_raw(
        cls,
        job_id: str,
        prompt: str,
        var: dict[str, Any],
    ) -> bytes:
        idx = int(var.get("index", 0))
        key = str(var.get("storage_key") or "")
        if key.startswith("dev_studio/"):
            p = STUDIO_JOBS_DIR / f"{job_id}_var_{idx}.wav"
            if p.is_file():
                return p.read_bytes()
            return _synthesize_dev_variation_wav(prompt, idx)

        s3 = get_s3_client()
        if s3 and settings.is_r2_configured and key:
            obj = await asyncio.to_thread(s3.get_object, Bucket=settings.R2_BUCKET, Key=key)
            return await asyncio.to_thread(obj["Body"].read)

        raise NotFoundError("Variation audio bytes not available")

    @classmethod
    async def _sync_job_from_r2_and_auto_draft(
        cls,
        job: VoiceCreationJobModel,
        db: AsyncSession,
    ) -> VoiceCreationJobModel:
        """Poll R2 receipt if job is running/queued, and auto-draft any ready variations."""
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

                    # Merge any existing draft_voice_id onto incoming variations
                    existing_by_idx = {
                        int(v.get("index", -1)): v for v in (job.variations_json or [])
                    }
                    merged_vars: list[dict[str, Any]] = []
                    for iv in incoming_vars:
                        idx = int(iv.get("index", -1))
                        prev = existing_by_idx.get(idx, {})
                        merged = dict(iv)
                        if prev.get("draft_voice_id"):
                            merged["draft_voice_id"] = prev["draft_voice_id"]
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
                    # Receipt not yet written by Colab worker
                    pass

            # Stale-job watchdog: if Colab VM was preempted or crashed before writing receipt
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
                    sp_timeout = dict(job.sampling_params_json or {})
                    sp_timeout["_stage"] = "Timed out"
                    job.sampling_params_json = sp_timeout
                    changed = True

        # Unequivocally auto-draft every completed (or partially ready) variation so nothing is ever lost
        if (
            job.status in ("complete", "failed")
            and not job.auto_drafted
            and (job.variations_json or [])
        ):
            drafted = await cls._ensure_variations_auto_drafted(job, db)
            if drafted:
                changed = True

        # Release the Colab GPU runtime once the job finishes or fails so it never triggers HTTP 412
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
    async def _ensure_variations_auto_drafted(
        cls,
        job: VoiceCreationJobModel,
        db: AsyncSession,
    ) -> bool:
        """Idempotently save all ready variations as Voice Studio Drafts (`status='draft'`)."""
        variations = [dict(v) for v in (job.variations_json or [])]
        if not variations:
            return False

        base_name = cls._default_draft_base_name(job.prompt, job.model_name)
        inferred_gender = _infer_gender_from_prompt(job.prompt)
        any_updated = False
        all_drafted = True

        for var in variations:
            if var.get("draft_voice_id"):
                continue
            idx = int(var.get("index", 0))
            try:
                wav_bytes = await cls._read_variation_wav_bytes_raw(job.id, job.prompt, var)
            except Exception as exc:
                logger.warning(
                    "Could not read WAV for auto-drafting job %s var %s: %s",
                    job.id,
                    idx,
                    exc,
                )
                all_drafted = False
                continue

            voice_id = str(uuid.uuid4())
            voice_name = f"{base_name} #{idx + 1}"[:255]
            storage_key = f"voices/{job.user_id}/{voice_id}/designed_var_{idx + 1}.wav"
            VoiceService._upload_file_bytes(wav_bytes, storage_key, "audio/wav")

            voice = VoiceModel(
                id=voice_id,
                user_id=job.user_id,
                project_id=None,
                name=voice_name,
                gender=inferred_gender,
                is_global=True,
                audio_storage_key=storage_key,
                reference_text=job.preview_text,
                description=job.prompt,
                duration_seconds=var.get("duration_seconds")
                or VoiceService._calculate_audio_duration(wav_bytes),
                default_seed=var.get("seed"),
                status="draft",
                source_type="design",
                design_settings_json={
                    "job_id": job.id,
                    "model_id": job.model_id,
                    "model_name": job.model_name,
                    "hf_repo": job.hf_repo,
                    "prompt": job.prompt,
                    "preview_text": job.preview_text,
                    "generate_preview_text": job.generate_preview_text,
                    "sampling_params": job.sampling_params_json,
                    "seed": var.get("seed"),
                    "variation_index": idx,
                    "auto_drafted": True,
                },
            )
            db.add(voice)
            var["draft_voice_id"] = voice_id
            any_updated = True

        if any_updated or (all_drafted and not job.auto_drafted):
            job.variations_json = variations
            job.auto_drafted = all_drafted
            return True
        return False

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
        model_id: str | None = None,
    ) -> dict[str, Any]:
        clean_prompt = prompt.strip()
        if len(clean_prompt) < 5:
            raise ValidationError("Please describe the voice (at least 5 characters).")

        adapter = get_voice_design_adapter(model_id)

        resolved_preview = (preview_text or "").strip()
        if generate_preview_text or not resolved_preview:
            resolved_preview = await generate_preview_text_for_prompt(clean_prompt)

        sampling = adapter.map_guidance(guidance_scale)
        seeds = [random.randint(1000, 999999) for _ in range(3)]
        job_id = f"vdstudio_{uuid.uuid4().hex[:12]}"

        job = VoiceCreationJobModel(
            id=job_id,
            user_id=user.id,
            model_id=adapter.info.id,
            model_name=adapter.info.name,
            hf_repo=adapter.info.hf_repo,
            prompt=clean_prompt,
            preview_text=resolved_preview,
            generate_preview_text=generate_preview_text,
            sampling_params_json=sampling,
            seeds_json=seeds,
            status="running",
            variations_json=[],
            auto_drafted=False,
        )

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
                        "sample_rate": adapter.info.sample_rate,
                        "gen_seconds": round(0.4 + idx * 0.15, 2),
                    }
                )
            job.variations_json = variations
            job.status = "complete"
            db.add(job)
            await db.flush()
            # Unequivocally auto-draft all 3 variations immediately
            await cls._ensure_variations_auto_drafted(job, db)
            await db.commit()
            await db.refresh(job)
            return job.to_payload()

        # Dispatch to Google Colab GPU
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
        if colab_account_id:
            candidates = [a for a in colab_accounts if a.id == colab_account_id] or colab_accounts[
                :1
            ]
        else:
            candidates = colab_accounts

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
            model_id=adapter.info.id,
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
                        remote_filename=f"novelova_vd_{job_id[:10]}.py",
                    )
                except Exception:
                    await ColabWorkerService.unassign_runtime(acct, endpoint)
                    raise
                chosen_account = acct
                chosen_endpoint = endpoint
                break
            except Exception as exc:
                last_err = exc
                logger.warning(
                    "Voice Design Colab dispatch failed on account '%s': %s", acct.label, exc
                )

        if not chosen_account or not chosen_endpoint:
            raise last_err or ValidationError("Failed to provision a Google Colab GPU runtime.")

        job.colab_account_id = chosen_account.id
        job.sampling_params_json = {**sampling, "_colab_endpoint": chosen_endpoint}
        db.add(job)
        await db.commit()
        await db.refresh(job)
        return job.to_payload()

    @classmethod
    async def list_jobs(
        cls,
        user_id: str,
        db: AsyncSession,
        limit: int = 15,
    ) -> list[dict[str, Any]]:
        """List user's recent Voice Design jobs, syncing active ones & auto-drafting completions."""
        stmt = (
            select(VoiceCreationJobModel)
            .where(VoiceCreationJobModel.user_id == user_id)
            .order_by(VoiceCreationJobModel.created_at.desc())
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
    async def _get_job_row(
        cls,
        job_id: str,
        user_id: str,
        db: AsyncSession,
    ) -> VoiceCreationJobModel:
        stmt = select(VoiceCreationJobModel).where(
            VoiceCreationJobModel.id == job_id,
            VoiceCreationJobModel.user_id == user_id,
        )
        job = (await db.execute(stmt)).scalar_one_or_none()
        if not job:
            raise NotFoundError(f"Voice Design Studio job '{job_id}' not found")
        return job

    @classmethod
    async def get_job(
        cls,
        job_id: str,
        user_id: str,
        db: AsyncSession,
    ) -> dict[str, Any]:
        job = await cls._get_job_row(job_id, user_id, db)
        await cls._sync_job_from_r2_and_auto_draft(job, db)
        return job.to_payload()

    @classmethod
    async def cancel_job(
        cls,
        job_id: str,
        user_id: str,
        db: AsyncSession,
    ) -> dict[str, Any]:
        """Cancel a running Voice Design job and immediately release its Colab GPU runtime."""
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
            raise NotFoundError(f"Variation #{variation_index} not ready yet")
        return await cls._read_variation_wav_bytes_raw(job.id, job.prompt, var)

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
        job = await cls._get_job_row(job_id, user.id, db)
        await cls._sync_job_from_r2_and_auto_draft(job, db)

        clean_indices = sorted({int(i) for i in variation_indices if 0 <= int(i) <= 2})
        if not clean_indices:
            raise ValidationError("Select at least 1 voice variation to save.")

        base_name = name.strip() or "Designed Voice"
        status_val = "draft" if destination == "draft" else "bank"
        gender_clean = gender.lower().strip()
        if gender_clean not in {"male", "female", "neutral"}:
            gender_clean = "neutral"

        variations = [dict(v) for v in (job.variations_json or [])]
        saved_voices: list[VoiceModel] = []
        multi = len(clean_indices) > 1

        for idx in clean_indices:
            var = next((v for v in variations if int(v.get("index", -1)) == idx), None)
            if not var:
                continue

            voice_name = f"{base_name} #{idx + 1}" if multi else base_name
            existing_id = var.get("draft_voice_id")
            existing_voice: VoiceModel | None = None
            if existing_id:
                existing_voice = (
                    await db.execute(
                        select(VoiceModel).where(
                            VoiceModel.id == existing_id,
                            VoiceModel.user_id == user.id,
                        )
                    )
                ).scalar_one_or_none()

            if existing_voice is not None:
                # Promote or update the auto-drafted voice in place (zero duplicates!)
                existing_voice.name = voice_name[:255]
                existing_voice.gender = gender_clean
                existing_voice.is_global = is_global
                existing_voice.status = status_val
                saved_voices.append(existing_voice)
                continue

            wav_bytes = await cls._read_variation_wav_bytes_raw(job.id, job.prompt, var)
            voice_id = str(uuid.uuid4())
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
                reference_text=job.preview_text,
                description=job.prompt,
                duration_seconds=var.get("duration_seconds")
                or VoiceService._calculate_audio_duration(wav_bytes),
                default_seed=var.get("seed"),
                status=status_val,
                source_type="design",
                design_settings_json={
                    "job_id": job.id,
                    "model_id": job.model_id,
                    "model_name": job.model_name,
                    "hf_repo": job.hf_repo,
                    "prompt": job.prompt,
                    "preview_text": job.preview_text,
                    "generate_preview_text": job.generate_preview_text,
                    "sampling_params": job.sampling_params_json,
                    "seed": var.get("seed"),
                    "variation_index": idx,
                },
            )
            db.add(voice)
            var["draft_voice_id"] = voice_id
            saved_voices.append(voice)

        if not saved_voices:
            raise ValidationError("No matching ready variations found to save.")

        job.variations_json = variations
        await db.commit()
        for v in saved_voices:
            await db.refresh(v)
        return saved_voices

    @classmethod
    async def sweep_in_flight_jobs(cls) -> int:
        """Background sweep: sync running Colab jobs and auto-draft completions even if tab closed."""
        from app.db.session import get_session_factory

        factory = get_session_factory()
        processed = 0
        async with factory() as db:
            stmt = (
                select(VoiceCreationJobModel)
                .where(
                    or_(
                        VoiceCreationJobModel.status.in_(("running", "queued")),
                        (VoiceCreationJobModel.status == "complete")
                        & (VoiceCreationJobModel.auto_drafted == False),  # noqa: E712
                    )
                )
                .order_by(VoiceCreationJobModel.created_at.desc())
                .limit(25)
            )
            jobs = list((await db.execute(stmt)).scalars().all())
            for job in jobs:
                try:
                    await cls._sync_job_from_r2_and_auto_draft(job, db)
                    processed += 1
                except Exception as exc:
                    logger.warning("Background voice creation sync failed for %s: %s", job.id, exc)
        return processed
