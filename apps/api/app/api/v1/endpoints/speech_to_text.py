"""Speech to Text Studio API endpoints."""

from __future__ import annotations

import json
import re
from typing import Any

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.user import UserModel
from app.services.speech_to_text import (
    SpeechToTextService,
    format_transcript_srt,
    format_transcript_txt,
    format_transcript_vtt,
)
from app.services.stt_models import DEFAULT_STT_MODEL_ID, list_stt_models
from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from fastapi.responses import Response
from novelova_core.exceptions import ValidationError
from novelova_core.models import ApiResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter()


class UpdateTranscriptionJobRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=255)
    speaker_names: dict[str, str] | None = Field(default=None)
    segments: list[dict[str, Any]] | None = Field(default=None)


def _safe_filename_slug(title: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9_\-]+", "_", (title or "transcript").strip()).strip("_")
    return (slug[:80] or "transcript").lower()


@router.get("/stt/models")
async def get_stt_models(
    current_user: UserModel = Depends(get_current_user),
):
    """List available T4-safe Speech-to-Text (ASR) models."""
    models = list_stt_models()
    return ApiResponse(
        data={"models": models, "total": len(models)}, message="STT models retrieved"
    )


@router.post("/stt/jobs", status_code=202)
async def create_stt_job(
    audio_file: UploadFile = File(...),
    model_id: str = Form(default=DEFAULT_STT_MODEL_ID),
    language: str | None = Form(default=None),
    diarize: bool = Form(default=True),
    word_timestamps: bool = Form(default=True),
    title: str | None = Form(default=None),
    colab_account_id: str | None = Form(default=None),
    allow_dev_offline: bool = Form(default=False),
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Upload audio/video (up to 250 MB) or recorded WAV and start a Speech to Text job."""
    raw_bytes = await audio_file.read()
    data = await SpeechToTextService.start_job(
        user=current_user,
        filename=audio_file.filename or "recording.wav",
        raw_bytes=raw_bytes,
        model_id=model_id,
        language=language,
        diarize=diarize,
        word_timestamps=word_timestamps,
        title=title,
        colab_account_id=colab_account_id,
        allow_dev_offline=allow_dev_offline,
        db=db,
    )
    return ApiResponse(data=data, message="Transcription started")


@router.get("/stt/jobs")
async def list_stt_jobs(
    limit: int = Query(default=30, ge=1, le=100),
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """List recent Speech to Text jobs for the current user."""
    jobs = await SpeechToTextService.list_jobs(current_user.id, db, limit=limit)
    return ApiResponse(
        data={"jobs": jobs, "total": len(jobs)}, message="Transcription jobs retrieved"
    )


@router.get("/stt/jobs/{job_id}")
async def get_stt_job(
    job_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Retrieve a transcription job with live status, speaker map, and word-level segments."""
    data = await SpeechToTextService.get_job(job_id, current_user.id, db)
    return ApiResponse(data=data, message="Transcription job retrieved")


@router.patch("/stt/jobs/{job_id}")
async def update_stt_job(
    job_id: str,
    payload: UpdateTranscriptionJobRequest,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Persist inline transcript edits, renamed speakers, or updated title."""
    data = await SpeechToTextService.update_job(
        job_id=job_id,
        user_id=current_user.id,
        title=payload.title,
        speaker_names=payload.speaker_names,
        segments=payload.segments,
        db=db,
    )
    return ApiResponse(data=data, message="Transcription updated")


@router.post("/stt/jobs/{job_id}/polish")
async def polish_stt_job(
    job_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Use Novelova's configured text-to-text LLM to spell-check and punctuate the transcript."""
    data = await SpeechToTextService.polish_job(job_id, current_user.id, db)
    return ApiResponse(data=data, message="Transcript polished")


@router.post("/stt/jobs/{job_id}/cancel")
async def cancel_stt_job(
    job_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Cancel an in-flight transcription job and immediately release its Colab GPU runtime."""
    data = await SpeechToTextService.cancel_job(job_id, current_user.id, db)
    return ApiResponse(data=data, message="Transcription cancelled")


@router.delete("/stt/jobs/{job_id}")
async def delete_stt_job(
    job_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Delete a transcription job."""
    await SpeechToTextService.delete_job(job_id, current_user.id, db)
    return ApiResponse(data={"job_id": job_id}, message="Transcription deleted")


@router.get("/stt/jobs/{job_id}/audio")
async def get_stt_job_audio(
    job_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Stream CORS-safe audio bytes for WaveSurfer.js playback."""
    audio_bytes, media_type = await SpeechToTextService.get_audio_bytes(job_id, current_user.id, db)
    return Response(
        content=audio_bytes,
        media_type=media_type,
        headers={"Cache-Control": "private, max-age=3600"},
    )


@router.get("/stt/jobs/{job_id}/export")
async def export_stt_job(
    job_id: str,
    format: str = Query(default="txt", pattern="^(txt|srt|vtt|json)$"),
    include_speakers: bool = Query(default=True),
    include_timestamps: bool = Query(default=True),
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Export a completed transcript as .txt, .srt, .vtt, or .json."""
    job = await SpeechToTextService.get_job(job_id, current_user.id, db)
    segments = list(job.get("segments") or [])
    speaker_names = dict(job.get("speaker_names") or {})
    slug = _safe_filename_slug(str(job.get("title") or "transcript"))

    fmt = format.lower().strip()
    if fmt == "txt":
        body = format_transcript_txt(
            segments,
            speaker_names,
            include_speakers=include_speakers,
            include_timestamps=include_timestamps,
        )
        media_type = "text/plain; charset=utf-8"
        ext = "txt"
    elif fmt == "srt":
        body = format_transcript_srt(segments, speaker_names, include_speakers=include_speakers)
        media_type = "application/x-subrip; charset=utf-8"
        ext = "srt"
    elif fmt == "vtt":
        body = format_transcript_vtt(segments, speaker_names, include_speakers=include_speakers)
        media_type = "text/vtt; charset=utf-8"
        ext = "vtt"
    elif fmt == "json":
        body = json.dumps(
            {
                "job_id": job["job_id"],
                "title": job["title"],
                "model_id": job["model_id"],
                "detected_language": job["detected_language"],
                "duration_seconds": job["duration_seconds"],
                "speaker_names": speaker_names,
                "full_text": job["full_text"],
                "segments": segments,
            },
            indent=2,
            ensure_ascii=False,
        )
        media_type = "application/json; charset=utf-8"
        ext = "json"
    else:
        raise ValidationError(f"Unsupported export format '{fmt}'.")

    return Response(
        content=body.encode("utf-8"),
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{slug}.{ext}"'},
    )
