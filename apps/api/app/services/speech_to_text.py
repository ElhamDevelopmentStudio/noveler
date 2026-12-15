"""Speech to Text Studio service (multi-model T4 Colab ASR, DB-persistent, exporters & LLM polish)."""

from __future__ import annotations

import asyncio
import io
import json
import math
import os
import re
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
from app.models.transcription_job import TranscriptionJobModel
from app.models.user import UserModel
from app.services.colab_worker import ColabWorkerService
from app.services.stt_models import DEFAULT_STT_MODEL_ID, get_stt_adapter
from novelova_core.exceptions import NotFoundError, ValidationError
from novelova_core.logging import setup_logger
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

logger = setup_logger("novelova.speech_to_text")

STUDIO_STT_JOBS_DIR = Path(tempfile.gettempdir()) / "novelova_stt_studio_jobs"

MAX_STT_UPLOAD_BYTES = 250 * 1024 * 1024  # 250 MB
ALLOWED_STT_EXTENSIONS = {".wav", ".mp3", ".m4a", ".ogg", ".flac", ".webm", ".mp4", ".mov"}

CONTENT_TYPE_BY_EXT: dict[str, str] = {
    ".wav": "audio/wav",
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".ogg": "audio/ogg",
    ".flac": "audio/flac",
    ".webm": "audio/webm",
    ".mp4": "video/mp4",
    ".mov": "video/quicktime",
}


def _resolve_speaker_label(speaker_id: str | None, speaker_names: dict[str, str] | None) -> str:
    raw = (speaker_id or "SPEAKER_00").strip() or "SPEAKER_00"
    if speaker_names and raw in speaker_names and speaker_names[raw].strip():
        return speaker_names[raw].strip()
    m = re.match(r"^SPEAKER_(\d+)$", raw, re.IGNORECASE)
    if m:
        return f"Speaker {int(m.group(1)) + 1}"
    return raw


def _format_srt_timestamp(seconds: float) -> str:
    ms_total = max(0, int(round(float(seconds) * 1000)))
    hours = ms_total // 3_600_000
    rem = ms_total % 3_600_000
    minutes = rem // 60_000
    rem %= 60_000
    secs = rem // 1000
    millis = rem % 1000
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def _format_vtt_timestamp(seconds: float) -> str:
    return _format_srt_timestamp(seconds).replace(",", ".")


def _format_clock_timestamp(seconds: float) -> str:
    total = max(0, int(round(float(seconds))))
    hours = total // 3600
    minutes = (total % 3600) // 60
    secs = total % 60
    if hours > 0:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def format_transcript_txt(
    segments: list[dict[str, Any]],
    speaker_names: dict[str, str] | None = None,
    *,
    include_speakers: bool = True,
    include_timestamps: bool = True,
) -> str:
    """Format segments into clean human-readable plain text."""
    lines: list[str] = []
    for seg in segments:
        text = str(seg.get("text") or "").strip()
        if not text:
            continue
        prefix_parts: list[str] = []
        if include_timestamps:
            prefix_parts.append(f"[{_format_clock_timestamp(seg.get('start', 0.0))}]")
        if include_speakers:
            prefix_parts.append(f"{_resolve_speaker_label(seg.get('speaker'), speaker_names)}:")
        if prefix_parts:
            lines.append(f"{' '.join(prefix_parts)} {text}")
        else:
            lines.append(text)
    return "\n\n".join(lines).strip()


def format_transcript_srt(
    segments: list[dict[str, Any]],
    speaker_names: dict[str, str] | None = None,
    *,
    include_speakers: bool = True,
) -> str:
    """Format segments into SubRip (.srt) subtitle format."""
    blocks: list[str] = []
    cue_num = 1
    for seg in segments:
        text = str(seg.get("text") or "").strip()
        if not text:
            continue
        start = float(seg.get("start", 0.0))
        end = max(start + 0.05, float(seg.get("end", start + 1.0)))
        if include_speakers:
            label = _resolve_speaker_label(seg.get("speaker"), speaker_names)
            body = f"{label}: {text}"
        else:
            body = text
        blocks.append(
            f"{cue_num}\n{_format_srt_timestamp(start)} --> {_format_srt_timestamp(end)}\n{body}"
        )
        cue_num += 1
    return "\n\n".join(blocks).strip() + ("\n" if blocks else "")


def format_transcript_vtt(
    segments: list[dict[str, Any]],
    speaker_names: dict[str, str] | None = None,
    *,
    include_speakers: bool = True,
) -> str:
    """Format segments into WebVTT (.vtt) subtitle format."""
    blocks: list[str] = ["WEBVTT"]
    for seg in segments:
        text = str(seg.get("text") or "").strip()
        if not text:
            continue
        start = float(seg.get("start", 0.0))
        end = max(start + 0.05, float(seg.get("end", start + 1.0)))
        if include_speakers:
            label = _resolve_speaker_label(seg.get("speaker"), speaker_names)
            body = f"<v {label}>{text}"
        else:
            body = text
        blocks.append(f"{_format_vtt_timestamp(start)} --> {_format_vtt_timestamp(end)}\n{body}")
    return "\n\n".join(blocks).strip() + "\n"


def _realign_segment_words(seg: dict[str, Any], new_text: str) -> list[dict[str, Any]]:
    """Keep word-level timestamps aligned when a segment's text is edited or polished."""
    old_words = list(seg.get("words") or [])
    tokens = [t for t in new_text.strip().split() if t]
    if not tokens:
        return []
    if old_words and len(old_words) == len(tokens):
        return [
            {
                "word": tok,
                "start": float(ow.get("start", seg.get("start", 0.0))),
                "end": float(ow.get("end", seg.get("end", 0.0))),
                "score": float(ow.get("score", 1.0)),
            }
            for ow, tok in zip(old_words, tokens, strict=False)
        ]
    # Distribute timestamps evenly across the segment span
    start = float(seg.get("start", 0.0))
    end = max(start + 0.1, float(seg.get("end", start + 1.0)))
    step = (end - start) / len(tokens)
    return [
        {
            "word": tok,
            "start": round(start + i * step, 3),
            "end": round(start + (i + 1) * step, 3),
            "score": 1.0,
        }
        for i, tok in enumerate(tokens)
    ]


async def polish_transcript_with_llm(
    segments: list[dict[str, Any]],
    speaker_names: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Use Novelova's configured text-to-text LLM to fix punctuation, capitalization, and typos."""
    if not segments:
        return []

    polished = [dict(s) for s in segments]

    try:
        from app.services.llm_client import call_llm_text

        # Process in chunks of up to 25 segments to stay well inside token limits
        chunk_size = 25
        for offset in range(0, len(polished), chunk_size):
            chunk = polished[offset : offset + chunk_size]
            numbered_lines = []
            for idx, seg in enumerate(chunk):
                speaker = _resolve_speaker_label(seg.get("speaker"), speaker_names)
                numbered_lines.append(f"{idx} | {speaker}: {str(seg.get('text') or '').strip()}")

            system_msg = (
                "You are a meticulous audio transcript copy editor. Fix punctuation, capitalization, "
                "and obvious speech-to-text mishearings in each numbered line while preserving the "
                "speaker's exact meaning, wording, and line count. Do NOT merge or split lines. "
                "Return ONLY a JSON object mapping each string index ('0', '1', ...) to the cleaned "
                "text (without the speaker prefix)."
            )
            user_msg = "\n".join(numbered_lines)
            raw = await call_llm_text(
                system_prompt=system_msg,
                user_prompt=user_msg,
                max_tokens=1800,
                temperature=0.2,
            )
            if raw:
                cleaned = raw.strip()
                if cleaned.startswith("```"):
                    cleaned = re.sub(
                        r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.DOTALL
                    ).strip()
                parsed = json.loads(cleaned)
                if isinstance(parsed, dict):
                    for idx, seg in enumerate(chunk):
                        updated = parsed.get(str(idx))
                        if isinstance(updated, str) and updated.strip():
                            seg["text"] = updated.strip()
                            seg["words"] = _realign_segment_words(seg, seg["text"])
        return polished
    except Exception as exc:
        logger.debug("LLM transcript polish fallback used: %s", exc)

    # Deterministic clean-up fallback (trim spacing, capitalize sentence starts, ensure terminal punctuation)
    for seg in polished:
        text = re.sub(r"\s+", " ", str(seg.get("text") or "").strip())
        if text:
            text = text[0].upper() + text[1:]
            if text[-1] not in ".!?…\"'":
                text += "."
            seg["text"] = text
            seg["words"] = _realign_segment_words(seg, text)
    return polished


def _build_dev_offline_transcript(
    title: str, duration_seconds: float
) -> tuple[list[dict[str, Any]], str]:
    """Generate a realistic 2-speaker word-timestamped transcript for offline preview & tests."""
    dur = max(6.0, float(duration_seconds or 12.0))
    script = [
        (
            "SPEAKER_00",
            0.0,
            0.34,
            "Welcome back to the studio. Let's review the opening narration for this chapter and check the pacing.",
        ),
        (
            "SPEAKER_01",
            0.36,
            0.68,
            "Sounds great. The vocal clarity is crisp, and the pause right before the reveal lands naturally.",
        ),
        (
            "SPEAKER_00",
            0.70,
            0.98,
            "Perfect. Once we polish the punctuation, we can export subtitles straight into our timeline.",
        ),
    ]
    segments: list[dict[str, Any]] = []
    for idx, (speaker, f_start, f_end, text) in enumerate(script):
        s_t = round(dur * f_start, 3)
        e_t = round(dur * f_end, 3)
        seg: dict[str, Any] = {
            "id": f"seg_{idx}",
            "speaker": speaker,
            "start": s_t,
            "end": e_t,
            "text": text,
            "words": [],
        }
        seg["words"] = _realign_segment_words(seg, text)
        segments.append(seg)
    full_text = " ".join(s["text"] for s in segments)
    return segments, full_text


def _estimate_wav_duration(raw_bytes: bytes) -> float | None:
    try:
        with wave.open(io.BytesIO(raw_bytes), "rb") as wf:
            fr = wf.getframerate()
            if fr > 0:
                return round(wf.getnframes() / float(fr), 2)
    except Exception:
        return None
    return None


def _synthesize_fallback_preview_wav(duration_sec: float = 8.0) -> bytes:
    """Create a gentle audible preview WAV if dev-offline audio is missing."""
    sr = 16000
    n = int(round(max(1.0, min(12.0, duration_sec)) * sr))
    samples = [
        0.15
        * math.sin(2.0 * math.pi * 220.0 * (i / sr))
        * (0.5 + 0.5 * math.sin(2.0 * math.pi * 0.5 * (i / sr)))
        for i in range(n)
    ]
    pcm = array("h", (max(-32767, min(32767, int(round(s * 32767.0)))) for s in samples))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    return buf.getvalue()


class SpeechToTextService:
    @staticmethod
    def _clean_title(filename: str | None) -> str:
        raw = Path(filename or "Recording").stem
        cleaned = re.sub(r"[_\-]+", " ", raw).strip()
        return (cleaned[:180] or "Untitled Recording").strip()

    @staticmethod
    def _upload_source_media(raw_bytes: bytes, storage_key: str, content_type: str) -> None:
        s3 = get_s3_client()
        if s3 and settings.is_r2_configured:
            s3.put_object(
                Bucket=settings.R2_BUCKET,
                Key=storage_key,
                Body=raw_bytes,
                ContentType=content_type,
            )

    @classmethod
    async def start_job(
        cls,
        *,
        user: UserModel,
        filename: str,
        raw_bytes: bytes,
        model_id: str | None,
        language: str | None,
        diarize: bool,
        word_timestamps: bool,
        title: str | None,
        colab_account_id: str | None,
        allow_dev_offline: bool,
        db: AsyncSession,
    ) -> dict[str, Any]:
        if not raw_bytes:
            raise ValidationError("Uploaded audio/video file is empty.")
        if len(raw_bytes) > MAX_STT_UPLOAD_BYTES:
            raise ValidationError(
                f"File exceeds the {MAX_STT_UPLOAD_BYTES // (1024 * 1024)} MB maximum upload limit."
            )

        ext = Path(filename or "audio.wav").suffix.lower() or ".wav"
        if ext not in ALLOWED_STT_EXTENSIONS:
            allowed = ", ".join(sorted(ALLOWED_STT_EXTENSIONS))
            raise ValidationError(f"Unsupported file format '{ext}'. Supported formats: {allowed}")

        adapter = get_stt_adapter(model_id or DEFAULT_STT_MODEL_ID)
        clean_lang = (language or "").strip().lower() or None
        if clean_lang in ("auto", "detect", "none"):
            clean_lang = None

        job_id = f"stt_{uuid.uuid4().hex[:12]}"
        resolved_title = (title or "").strip()[:255] or cls._clean_title(filename)
        content_type = CONTENT_TYPE_BY_EXT.get(ext, "application/octet-stream")
        source_key = (
            f"dev_stt_studio/{job_id}/source{ext}"
            if allow_dev_offline
            else f"stt/{user.id}/{job_id}/source{ext}"
        )

        # Save local cache copy for fast waveform playback / dev-offline
        STUDIO_STT_JOBS_DIR.mkdir(parents=True, exist_ok=True)
        local_path = STUDIO_STT_JOBS_DIR / f"{job_id}_source{ext}"
        await asyncio.to_thread(local_path.write_bytes, raw_bytes)

        wav_dur = _estimate_wav_duration(raw_bytes) if ext == ".wav" else None

        job = TranscriptionJobModel(
            id=job_id,
            user_id=user.id,
            title=resolved_title,
            source_storage_key=source_key,
            model_id=adapter.info.id,
            model_name=adapter.info.name,
            hf_repo=adapter.info.hf_repo,
            language=clean_lang,
            detected_language=clean_lang,
            diarize=bool(diarize and adapter.info.supports_diarization),
            word_timestamps=bool(word_timestamps and adapter.info.supports_word_timestamps),
            duration_seconds=wav_dur,
            status="running",
            stage="Uploading audio...",
            segments_json=[],
            speaker_names_json={},
        )

        if allow_dev_offline:
            dur = wav_dur or 12.0
            segments, full_text = _build_dev_offline_transcript(resolved_title, dur)
            job.duration_seconds = round(dur, 2)
            job.detected_language = clean_lang or "en"
            job.segments_json = segments
            job.full_text = full_text
            job.status = "complete"
            job.stage = "Complete"
            db.add(job)
            await db.commit()
            await db.refresh(job)
            return job.to_payload(include_segments=True)

        # Upload source media to R2 so Colab GPU can fetch it
        if not settings.is_r2_configured:
            raise ValidationError(
                "Cloudflare R2 storage is not configured. Configure R2 credentials or enable Offline Preview."
            )
        await asyncio.to_thread(cls._upload_source_media, raw_bytes, source_key, content_type)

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
                f"{adapter.info.name} requires a Hugging Face access token (for pyannote speaker diarization). "
                "Add your HF token in Profile → Developer Settings or switch to Whisper Large v3 Turbo."
            )

        script_src = adapter.build_colab_script(
            job_id=job_id,
            source_storage_key=source_key,
            language=clean_lang,
            diarize=job.diarize,
            word_timestamps=job.word_timestamps,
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
                        remote_filename=f"novelova_stt_{job_id[:10]}.py",
                    )
                except Exception:
                    await ColabWorkerService.unassign_runtime(acct, endpoint)
                    raise
                chosen_account = acct
                chosen_endpoint = endpoint
                break
            except Exception as exc:
                last_err = exc
                logger.warning("STT Colab dispatch failed on '%s': %s", acct.label, exc)

        if not chosen_account or not chosen_endpoint:
            raise last_err or ValidationError("Failed to provision a Google Colab GPU runtime.")

        job.colab_account_id = chosen_account.id
        job.colab_endpoint = chosen_endpoint
        job.stage = "Provisioning Colab GPU..."
        db.add(job)
        await db.commit()
        await db.refresh(job)
        return job.to_payload(include_segments=True)

    @classmethod
    async def _unassign_job_colab(cls, job: TranscriptionJobModel, db: AsyncSession) -> None:
        if not job.colab_endpoint or not job.colab_account_id:
            return
        account = (
            await db.execute(
                select(ColabAccountModel).where(ColabAccountModel.id == job.colab_account_id)
            )
        ).scalar_one_or_none()
        if account:
            try:
                await ColabWorkerService.unassign_runtime(account, job.colab_endpoint)
            except Exception as exc:
                logger.debug("STT Colab unassign ignored for %s: %s", job.id, exc)
        job.colab_endpoint = None

    @classmethod
    async def _sync_job_from_r2(cls, job: TranscriptionJobModel, db: AsyncSession) -> None:
        if job.status not in ("running", "queued"):
            return

        s3 = get_s3_client()
        receipt: dict[str, Any] | None = None
        if s3 and settings.is_r2_configured:
            try:
                obj = await asyncio.to_thread(
                    s3.get_object,
                    Bucket=settings.R2_BUCKET,
                    Key=f"jobs/{job.id}/receipt.json",
                )
                raw = await asyncio.to_thread(obj["Body"].read)
                receipt = json.loads(raw.decode("utf-8"))
            except Exception:
                receipt = None

        if receipt:
            if receipt.get("stage"):
                job.stage = str(receipt["stage"])[:255]
            r_status = str(receipt.get("status") or "").lower()
            if r_status == "failed":
                job.status = "failed"
                job.stage = "Failed"
                job.error_message = str(
                    receipt.get("error") or "Transcription failed on Colab GPU."
                )
                await cls._unassign_job_colab(job, db)
                await db.commit()
                await db.refresh(job)
                return
            if r_status == "complete":
                transcript_key = str(
                    receipt.get("transcript_key") or f"jobs/{job.id}/transcript.json"
                )
                try:
                    t_obj = await asyncio.to_thread(
                        s3.get_object,
                        Bucket=settings.R2_BUCKET,
                        Key=transcript_key,
                    )
                    t_raw = await asyncio.to_thread(t_obj["Body"].read)
                    t_data = json.loads(t_raw.decode("utf-8"))
                    job.segments_json = list(t_data.get("segments") or [])
                    job.full_text = str(t_data.get("full_text") or "").strip()
                    job.detected_language = t_data.get("detected_language") or job.language
                    if t_data.get("duration_seconds") is not None:
                        job.duration_seconds = float(t_data["duration_seconds"])
                    job.status = "complete"
                    job.stage = "Complete"
                    job.error_message = None
                except Exception as exc:
                    job.status = "failed"
                    job.stage = "Failed"
                    job.error_message = f"Failed to load transcript payload from storage: {exc}"
                await cls._unassign_job_colab(job, db)
                await db.commit()
                await db.refresh(job)
                return

            # Still running with fresh stage
            await db.commit()
            return

        # Stale watchdog: 25 minutes without completion (generous for long podcasts up to 250 MB)
        created = job.created_at
        if created and created.tzinfo is None:
            created = created.replace(tzinfo=UTC)
        if created and datetime.now(UTC) - created > timedelta(minutes=25):
            job.status = "failed"
            job.stage = "Timed out"
            job.error_message = "Transcription timed out waiting for Colab GPU worker."
            await cls._unassign_job_colab(job, db)
            await db.commit()
            await db.refresh(job)

    @classmethod
    async def _get_job_row(
        cls, job_id: str, user_id: str, db: AsyncSession
    ) -> TranscriptionJobModel:
        stmt = select(TranscriptionJobModel).where(
            TranscriptionJobModel.id == job_id,
            TranscriptionJobModel.user_id == user_id,
        )
        job = (await db.execute(stmt)).scalar_one_or_none()
        if not job:
            raise NotFoundError(f"Transcription job '{job_id}' not found")
        return job

    @classmethod
    async def list_jobs(
        cls, user_id: str, db: AsyncSession, limit: int = 30
    ) -> list[dict[str, Any]]:
        stmt = (
            select(TranscriptionJobModel)
            .where(TranscriptionJobModel.user_id == user_id)
            .order_by(TranscriptionJobModel.created_at.desc())
            .limit(max(1, min(100, limit)))
        )
        jobs = list((await db.execute(stmt)).scalars().all())
        synced = 0
        for job in jobs:
            if job.status in ("running", "queued") and synced < 5:
                await cls._sync_job_from_r2(job, db)
                synced += 1
        return [j.to_payload(include_segments=False) for j in jobs]

    @classmethod
    async def get_job(cls, job_id: str, user_id: str, db: AsyncSession) -> dict[str, Any]:
        job = await cls._get_job_row(job_id, user_id, db)
        await cls._sync_job_from_r2(job, db)
        return job.to_payload(include_segments=True)

    @classmethod
    async def update_job(
        cls,
        *,
        job_id: str,
        user_id: str,
        title: str | None,
        speaker_names: dict[str, str] | None,
        segments: list[dict[str, Any]] | None,
        db: AsyncSession,
    ) -> dict[str, Any]:
        job = await cls._get_job_row(job_id, user_id, db)
        if title is not None and title.strip():
            job.title = title.strip()[:255]
        if speaker_names is not None:
            clean_map = {
                str(k).strip(): str(v).strip()[:80]
                for k, v in speaker_names.items()
                if str(k).strip() and str(v).strip()
            }
            job.speaker_names_json = clean_map
        if segments is not None:
            existing_by_id = {str(s.get("id")): s for s in (job.segments_json or [])}
            updated_segs: list[dict[str, Any]] = []
            for idx, seg in enumerate(segments):
                seg_id = str(seg.get("id") or f"seg_{idx}")
                text = str(seg.get("text") or "").strip()
                prev = existing_by_id.get(seg_id) or {}
                merged: dict[str, Any] = {
                    "id": seg_id,
                    "speaker": str(seg.get("speaker") or prev.get("speaker") or "SPEAKER_00"),
                    "start": round(float(seg.get("start", prev.get("start", 0.0))), 3),
                    "end": round(float(seg.get("end", prev.get("end", 0.0))), 3),
                    "text": text,
                    "words": list(
                        seg.get("words")
                        if seg.get("words") is not None
                        else prev.get("words") or []
                    ),
                }
                if prev.get("text") != text:
                    merged["words"] = _realign_segment_words(merged, text)
                updated_segs.append(merged)
            job.segments_json = updated_segs
            job.full_text = " ".join(s["text"] for s in updated_segs if s["text"]).strip()

        await db.commit()
        await db.refresh(job)
        return job.to_payload(include_segments=True)

    @classmethod
    async def polish_job(cls, job_id: str, user_id: str, db: AsyncSession) -> dict[str, Any]:
        job = await cls._get_job_row(job_id, user_id, db)
        if job.status != "complete" or not job.segments_json:
            raise ValidationError("Transcript is not ready to polish yet.")
        polished = await polish_transcript_with_llm(job.segments_json, job.speaker_names_json)
        job.segments_json = polished
        job.full_text = " ".join(s["text"] for s in polished if s.get("text")).strip()
        await db.commit()
        await db.refresh(job)
        return job.to_payload(include_segments=True)

    @classmethod
    async def cancel_job(cls, job_id: str, user_id: str, db: AsyncSession) -> dict[str, Any]:
        job = await cls._get_job_row(job_id, user_id, db)
        if job.status in ("running", "queued"):
            job.status = "failed"
            job.stage = "Cancelled"
            job.error_message = "Cancelled by user."
            await cls._unassign_job_colab(job, db)
            await db.commit()
            await db.refresh(job)
        return job.to_payload(include_segments=True)

    @classmethod
    async def delete_job(cls, job_id: str, user_id: str, db: AsyncSession) -> None:
        job = await cls._get_job_row(job_id, user_id, db)
        if job.status in ("running", "queued"):
            await cls._unassign_job_colab(job, db)
        # Best-effort remove local cache
        ext = Path(job.source_storage_key).suffix.lower() or ".wav"
        local_path = STUDIO_STT_JOBS_DIR / f"{job.id}_source{ext}"
        if local_path.is_file():
            try:
                os.remove(local_path)
            except OSError:
                pass
        await db.delete(job)
        await db.commit()

    @classmethod
    async def get_audio_bytes(
        cls, job_id: str, user_id: str, db: AsyncSession
    ) -> tuple[bytes, str]:
        job = await cls._get_job_row(job_id, user_id, db)
        ext = Path(job.source_storage_key).suffix.lower() or ".wav"
        media_type = CONTENT_TYPE_BY_EXT.get(ext, "audio/wav")

        local_path = STUDIO_STT_JOBS_DIR / f"{job.id}_source{ext}"
        if local_path.is_file():
            return await asyncio.to_thread(local_path.read_bytes), media_type

        if job.source_storage_key.startswith("dev_stt_studio/"):
            return _synthesize_fallback_preview_wav(job.duration_seconds or 8.0), "audio/wav"

        s3 = get_s3_client()
        if s3 and settings.is_r2_configured:
            obj = await asyncio.to_thread(
                s3.get_object,
                Bucket=settings.R2_BUCKET,
                Key=job.source_storage_key,
            )
            data = await asyncio.to_thread(obj["Body"].read)
            return data, media_type

        raise NotFoundError("Source audio bytes are not available.")

    @classmethod
    async def sweep_in_flight_jobs(cls) -> int:
        """Background sweep: poll R2 receipts for in-flight Speech to Text Colab jobs."""
        from app.db.session import get_session_factory

        factory = get_session_factory()
        processed = 0
        async with factory() as db:
            stmt = (
                select(TranscriptionJobModel)
                .where(TranscriptionJobModel.status.in_(("running", "queued")))
                .order_by(TranscriptionJobModel.created_at.desc())
                .limit(20)
            )
            jobs = list((await db.execute(stmt)).scalars().all())
            for job in jobs:
                try:
                    await cls._sync_job_from_r2(job, db)
                    processed += 1
                except Exception as exc:
                    logger.warning("Background STT sync failed for %s: %s", job.id, exc)
        return processed
