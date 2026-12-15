from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.user import UserModel
from app.schemas.voice_design import (
    BuildDossiersRequestSchema,
    BuildDossiersResponseSchema,
    VoiceDesignJobListResponse,
    VoiceDesignJobResponseSchema,
    VoiceDesignRequestSchema,
)
from app.services.dossier import CharacterDossierService
from app.services.voice import VoiceService
from app.services.voice_creation import (
    StandaloneVoiceCreationService,
    generate_preview_text_for_prompt,
)
from app.services.voice_design import VoiceDesignService
from app.services.voice_design_models import (
    DEFAULT_VOICE_DESIGN_MODEL_ID,
    list_voice_design_models,
)
from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from novelova_core.models import ApiResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter()


class StandalonePreviewTextRequest(BaseModel):
    prompt: str = Field(..., min_length=3, max_length=1500)


class StandaloneVoiceDesignRequest(BaseModel):
    prompt: str = Field(..., min_length=5, max_length=1500)
    preview_text: str | None = Field(default=None, max_length=1500)
    generate_preview_text: bool = Field(default=True)
    guidance_scale: float = Field(default=0.5, ge=0.0, le=1.0)
    model_id: str = Field(default=DEFAULT_VOICE_DESIGN_MODEL_ID, max_length=120)
    colab_account_id: str | None = Field(default=None)
    allow_dev_offline: bool = Field(default=False)


class StandaloneVoiceSaveRequest(BaseModel):
    variation_indices: list[int] = Field(..., min_length=1, max_length=3)
    name: str = Field(..., min_length=1, max_length=120)
    gender: str = Field(default="neutral")
    destination: str = Field(default="bank", pattern="^(bank|draft)$")
    is_global: bool = Field(default=True)


@router.get("/voice-design/models")
async def get_voice_design_models(
    current_user: UserModel = Depends(get_current_user),
):
    """List available zero-reference Voice Design models with T4 specs and guidance modes."""
    models = list_voice_design_models()
    return ApiResponse(
        data={"models": models, "total": len(models)}, message="Voice Design models retrieved"
    )


@router.post("/voice-design/preview-text")
async def generate_voice_design_preview_text(
    payload: StandalonePreviewTextRequest,
    current_user: UserModel = Depends(get_current_user),
):
    """Generate a tailored audition script matching the user's voice description prompt."""
    text = await generate_preview_text_for_prompt(payload.prompt)
    return ApiResponse(data={"preview_text": text}, message="Preview text generated")


@router.post("/voice-design/standalone", status_code=202)
async def create_standalone_voice_design(
    payload: StandaloneVoiceDesignRequest,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Run standalone Voice Design generating 3 seed variations on Google Colab."""
    data = await StandaloneVoiceCreationService.start_job(
        user=current_user,
        prompt=payload.prompt,
        preview_text=payload.preview_text,
        generate_preview_text=payload.generate_preview_text,
        guidance_scale=payload.guidance_scale,
        colab_account_id=payload.colab_account_id,
        allow_dev_offline=payload.allow_dev_offline,
        db=db,
        model_id=payload.model_id,
    )
    return ApiResponse(data=data, message="Voice Design generation started")


@router.get("/voice-design/standalone/jobs")
async def list_standalone_voice_design_jobs(
    limit: int = Query(default=15, ge=1, le=50),
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """List recent standalone Voice Design jobs for the current user (survives page refresh)."""
    jobs = await StandaloneVoiceCreationService.list_jobs(current_user.id, db, limit=limit)
    return ApiResponse(
        data={"jobs": jobs, "total": len(jobs)}, message="Voice Design jobs retrieved"
    )


@router.get("/voice-design/standalone/{job_id}")
async def get_standalone_voice_design_job(
    job_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Poll standalone Voice Design job status and 3 generated variations."""
    data = await StandaloneVoiceCreationService.get_job(job_id, current_user.id, db)
    return ApiResponse(data=data, message="Voice Design job retrieved")


@router.post("/voice-design/standalone/{job_id}/cancel")
async def cancel_standalone_voice_design_job(
    job_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Cancel an in-flight Voice Design job and release its Colab GPU runtime immediately."""
    data = await StandaloneVoiceCreationService.cancel_job(job_id, current_user.id, db)
    return ApiResponse(data=data, message="Voice Design job cancelled")


@router.get("/voice-design/standalone/{job_id}/audio/{variation_index}")
async def get_standalone_voice_design_audio(
    job_id: str,
    variation_index: int,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Stream CORS-safe WAV bytes for one Voice Design variation (0, 1, or 2)."""
    wav_bytes = await StandaloneVoiceCreationService.get_variation_audio_bytes(
        job_id, variation_index, current_user.id, db
    )
    return Response(
        content=wav_bytes,
        media_type="audio/wav",
        headers={"Cache-Control": "private, max-age=3600"},
    )


@router.post("/voice-design/standalone/{job_id}/save")
async def save_standalone_voice_design_variations(
    job_id: str,
    payload: StandaloneVoiceSaveRequest,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Save 1, 2, or all 3 generated voice variations to Voice Bank (default) or Voice Studio Draft."""
    voices = await StandaloneVoiceCreationService.save_selected_variations(
        job_id=job_id,
        user=current_user,
        variation_indices=payload.variation_indices,
        name=payload.name,
        gender=payload.gender,
        destination=payload.destination,
        is_global=payload.is_global,
        db=db,
    )
    return ApiResponse(
        data={"voices": [VoiceService.to_response(v) for v in voices], "count": len(voices)},
        message=f"Saved {len(voices)} voice(s) to {'Voice Studio Drafts' if payload.destination == 'draft' else 'Voice Bank'}",
    )


@router.post(
    "/voice-design", response_model=ApiResponse[VoiceDesignJobResponseSchema], status_code=202
)
async def create_voice_design_job(
    payload: VoiceDesignRequestSchema,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ApiResponse[VoiceDesignJobResponseSchema]:
    """
    Launch a manual batched Kaggle Qwen3-TTS-12Hz-1.7B-VoiceDesign job for selected characters.
    Generated clips are registered in the Voice Collection with character name & VoiceDesign prompt description.
    """
    job = await VoiceDesignService.start_voice_design_job(
        payload=payload,
        user_id=current_user.id,
        db=db,
    )
    return ApiResponse(
        data=VoiceDesignJobResponseSchema.model_validate(job),
        message=f"VoiceDesign job enqueued for {job.total_characters} character(s)",
    )


@router.get("/voice-design/{job_id}", response_model=ApiResponse[VoiceDesignJobResponseSchema])
async def get_voice_design_job(
    job_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ApiResponse[VoiceDesignJobResponseSchema]:
    """Get real-time status and generated voice results for a VoiceDesign job."""
    job = await VoiceDesignService.get_job(job_id=job_id, user_id=current_user.id, db=db)
    return ApiResponse(
        data=VoiceDesignJobResponseSchema.model_validate(job),
        message="VoiceDesign job retrieved",
    )


@router.get(
    "/projects/{project_id}/voice-design/jobs",
    response_model=ApiResponse[VoiceDesignJobListResponse],
)
async def list_project_voice_design_jobs(
    project_id: str,
    limit: int = Query(default=20, ge=1, le=100),
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ApiResponse[VoiceDesignJobListResponse]:
    """List recent VoiceDesign jobs for a project."""
    jobs = await VoiceDesignService.list_project_jobs(
        project_id=project_id,
        user_id=current_user.id,
        db=db,
        limit=limit,
    )
    items = [VoiceDesignJobResponseSchema.model_validate(j) for j in jobs]
    return ApiResponse(
        data=VoiceDesignJobListResponse(jobs=items, total=len(items)),
        message="VoiceDesign jobs retrieved",
    )


@router.post(
    "/projects/{project_id}/characters/dossiers/generate",
    response_model=ApiResponse[BuildDossiersResponseSchema],
)
async def generate_character_dossiers(
    project_id: str,
    payload: BuildDossiersRequestSchema,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ApiResponse[BuildDossiersResponseSchema]:
    """Build or refresh structured Character Dossiers (and VoiceDesign prompts) from tagged chapters."""
    result = await CharacterDossierService.build_project_dossiers(
        project_id=project_id,
        db=db,
        character_ids=payload.character_ids,
        refresh=payload.refresh,
        max_excerpts=payload.max_excerpts_per_character,
    )
    return ApiResponse(
        data=result,
        message=f"Generated {result.generated_count} character dossier(s) (skipped {result.skipped_count})",
    )
