"""Standalone Sound Effects Studio API endpoints."""

from __future__ import annotations

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.user import UserModel
from app.services.sfx import SFXService
from app.services.sfx_creation import (
    StandaloneSfxCreationService,
    sharpen_sfx_prompt_with_llm,
)
from app.services.sfx_design_models import (
    DEFAULT_SFX_MODEL_ID,
    list_sfx_design_models,
)
from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from novelova_core.models import ApiResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter()


class SharpenSfxPromptRequest(BaseModel):
    prompt: str = Field(..., min_length=2, max_length=1500)
    looping: bool = Field(default=False)


class StandaloneSfxCreateRequest(BaseModel):
    prompt: str = Field(..., min_length=3, max_length=1500)
    original_prompt: str | None = Field(default=None, max_length=1500)
    model_id: str = Field(default=DEFAULT_SFX_MODEL_ID, max_length=120)
    duration_seconds: float | None = Field(default=None, ge=0.5, le=47.0)
    duration_auto: bool = Field(default=True)
    looping: bool = Field(default=False)
    prompt_influence: float = Field(default=0.5, ge=0.0, le=1.0)
    category: str | None = Field(default=None)
    colab_account_id: str | None = Field(default=None)
    allow_dev_offline: bool = Field(default=False)


class StandaloneSfxSaveRequest(BaseModel):
    variation_indices: list[int] = Field(..., min_length=1, max_length=3)
    name: str = Field(..., min_length=1, max_length=120)
    category: str = Field(default="foley")
    destination: str = Field(default="bank", pattern="^(bank|draft)$")
    is_global: bool = Field(default=True)


@router.get("/sfx-creation/models")
async def get_sfx_creation_models(
    current_user: UserModel = Depends(get_current_user),
):
    """List available T4-safe Text-to-SFX models."""
    models = list_sfx_design_models()
    return ApiResponse(
        data={"models": models, "total": len(models)}, message="SFX models retrieved"
    )


@router.post("/sfx-creation/sharpen-prompt")
async def sharpen_sfx_prompt(
    payload: SharpenSfxPromptRequest,
    current_user: UserModel = Depends(get_current_user),
):
    """Use Novelova's configured text-to-text LLM to sharpen a casual SFX idea into an acoustic prompt."""
    result = await sharpen_sfx_prompt_with_llm(payload.prompt, looping=payload.looping)
    return ApiResponse(data=result, message="SFX prompt sharpened")


@router.post("/sfx-creation/standalone", status_code=202)
async def create_standalone_sfx(
    payload: StandaloneSfxCreateRequest,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Run standalone SFX generation producing 3 seed takes on Google Colab (auto-drafted)."""
    data = await StandaloneSfxCreationService.start_job(
        user=current_user,
        prompt=payload.prompt,
        original_prompt=payload.original_prompt,
        model_id=payload.model_id,
        duration_seconds=payload.duration_seconds,
        duration_auto=payload.duration_auto,
        looping=payload.looping,
        prompt_influence=payload.prompt_influence,
        category=payload.category,
        colab_account_id=payload.colab_account_id,
        allow_dev_offline=payload.allow_dev_offline,
        db=db,
    )
    return ApiResponse(data=data, message="Sound effect generation started")


@router.get("/sfx-creation/standalone/jobs")
async def list_standalone_sfx_jobs(
    limit: int = Query(default=15, ge=1, le=50),
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """List recent standalone SFX Studio jobs (survives page refresh)."""
    jobs = await StandaloneSfxCreationService.list_jobs(current_user.id, db, limit=limit)
    return ApiResponse(data={"jobs": jobs, "total": len(jobs)}, message="SFX jobs retrieved")


@router.get("/sfx-creation/standalone/{job_id}")
async def get_standalone_sfx_job(
    job_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Poll standalone SFX job status, live stage, and 3 takes."""
    data = await StandaloneSfxCreationService.get_job(job_id, current_user.id, db)
    return ApiResponse(data=data, message="SFX job retrieved")


@router.post("/sfx-creation/standalone/{job_id}/cancel")
async def cancel_standalone_sfx_job(
    job_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Cancel a running SFX job and immediately release its Colab GPU runtime."""
    data = await StandaloneSfxCreationService.cancel_job(job_id, current_user.id, db)
    return ApiResponse(data=data, message="SFX job cancelled")


@router.get("/sfx-creation/standalone/{job_id}/audio/{variation_index}")
async def get_standalone_sfx_audio(
    job_id: str,
    variation_index: int,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Stream CORS-safe WAV bytes for one SFX take (0, 1, or 2)."""
    wav_bytes = await StandaloneSfxCreationService.get_variation_audio_bytes(
        job_id, variation_index, current_user.id, db
    )
    return Response(
        content=wav_bytes,
        media_type="audio/wav",
        headers={"Cache-Control": "private, max-age=3600"},
    )


@router.post("/sfx-creation/standalone/{job_id}/save")
async def save_standalone_sfx_variations(
    job_id: str,
    payload: StandaloneSfxSaveRequest,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Promote or rename 1, 2, or all 3 auto-drafted SFX takes to Sound Bank or Draft."""
    items = await StandaloneSfxCreationService.save_selected_variations(
        job_id=job_id,
        user=current_user,
        variation_indices=payload.variation_indices,
        name=payload.name,
        category=payload.category,
        destination=payload.destination,
        is_global=payload.is_global,
        db=db,
    )
    return ApiResponse(
        data={"items": [SFXService.to_response(i) for i in items], "count": len(items)},
        message=f"Saved {len(items)} sound(s) to {'Drafts' if payload.destination == 'draft' else 'Sound Bank'}",
    )
