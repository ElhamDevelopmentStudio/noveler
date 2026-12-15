from typing import Any

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.user import UserModel
from app.schemas.voice import (
    MakeDefaultVoiceResponseSchema,
    VoiceListResponse,
    VoiceResponseSchema,
)
from app.services.attachment import AttachmentService
from app.services.voice import VoiceService
from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from fastapi.responses import FileResponse, Response
from novelova_core.exceptions import NotFoundError, ValidationError
from novelova_core.models import ApiResponse
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter()


@router.get("", response_model=ApiResponse[VoiceListResponse])
async def list_voices(
    project_id: str | None = Query(
        None, description="Project ID to include local project voices alongside global voices"
    ),
    status: str = Query(
        "bank", description="Filter by voice status: 'bank' (default), 'draft', or 'all'"
    ),
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ApiResponse[VoiceListResponse]:
    """Retrieve all global voices and any project-specific voices belonging to the authenticated user."""
    voices = await VoiceService.list_voices(
        user_id=current_user.id,
        project_id=project_id,
        db=db,
        status=status,
    )
    def_male_id, def_female_id = await VoiceService.get_project_defaults(project_id, db)
    items = [VoiceService.to_response(v, def_male_id, def_female_id) for v in voices]
    return ApiResponse(
        data=VoiceListResponse(
            voices=items,
            total=len(items),
            default_male_voice_id=def_male_id,
            default_female_voice_id=def_female_id,
        ),
        message="Voices retrieved successfully",
    )


@router.post("", response_model=ApiResponse[VoiceResponseSchema])
async def create_voice(
    name: str = Form(..., description="Display name for the voice"),
    gender: str = Form("neutral", description="male, female, or neutral"),
    is_global: bool = Form(True, description="True if available across all projects"),
    project_id: str | None = Form(
        None, description="Optional project ID if scoped to single project"
    ),
    reference_text: str | None = Form(None, description="Optional transcript of the audio sample"),
    description: str | None = Form(
        None, description="Optional voice description or VoiceDesign prompt"
    ),
    status: str = Form(
        "bank",
        description="Destination: 'bank' (Voice Bank, default) or 'draft' (Voice Studio Draft)",
    ),
    source_type: str = Form("upload", description="Origin: 'upload', 'clone', or 'design'"),
    audio_file: UploadFile = File(..., description="Reference audio file (.wav, .mp3, .m4a)"),
    avatar_file: UploadFile | None = File(None, description="Optional voice avatar image"),
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ApiResponse[VoiceResponseSchema]:
    """Upload a new reference voice sample with optional avatar and scope settings."""
    voice = await VoiceService.create_voice(
        user_id=current_user.id,
        name=name,
        audio_file=audio_file,
        gender=gender,
        is_global=is_global,
        project_id=project_id,
        reference_text=reference_text,
        description=description,
        status=status,
        source_type=source_type,
        avatar_file=avatar_file,
        db=db,
    )
    def_male_id, def_female_id = await VoiceService.get_project_defaults(project_id, db)
    return ApiResponse(
        data=VoiceService.to_response(voice, def_male_id, def_female_id),
        message=f"Voice '{voice.name}' created successfully",
    )


@router.post("/clean-reference")
async def clean_voice_reference_audio(
    audio_file: UploadFile = File(..., description="16-bit PCM WAV reference audio to clean"),
    current_user: UserModel = Depends(get_current_user),
):
    """Opt-in Voice Reference Cleaning (Phase 6): returns cleaned WAV bytes with before/after RMS headers for A/B preview."""
    from app.services.audio_qa import clean_voice_reference_wav_bytes

    raw_bytes = await audio_file.read()
    try:
        cleaned_bytes, metrics = clean_voice_reference_wav_bytes(
            raw_bytes,
            filename=audio_file.filename,
        )
    except Exception as exc:
        raise ValidationError(f"Could not clean reference audio: {exc}") from exc

    return Response(
        content=cleaned_bytes,
        media_type="audio/wav",
        headers={
            "X-Before-Rms-Dbfs": str(metrics["before"]["rms_dbfs"]),
            "X-After-Rms-Dbfs": str(metrics["after"]["rms_dbfs"]),
            "X-Applied-Gain-Db": str(metrics["applied_gain_db"]),
            "Cache-Control": "no-store",
        },
    )


@router.post("/{voice_id}/publish", response_model=ApiResponse[VoiceResponseSchema])
async def publish_voice_draft(
    voice_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ApiResponse[VoiceResponseSchema]:
    """Promote a Voice Studio draft into the user's global Voice Bank."""
    voice = await VoiceService.get_voice_by_id(voice_id, current_user.id, db)
    voice.status = "bank"
    await db.commit()
    await db.refresh(voice)
    return ApiResponse(
        data=VoiceService.to_response(voice),
        message=f"Voice '{voice.name}' published to Voice Bank",
    )


@router.get("/{voice_id}", response_model=ApiResponse[VoiceResponseSchema])
async def get_voice(
    voice_id: str,
    project_id: str | None = Query(None),
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ApiResponse[VoiceResponseSchema]:
    """Get details of a specific voice."""
    voice = await VoiceService.get_voice_by_id(voice_id, current_user.id, db)
    def_male_id, def_female_id = await VoiceService.get_project_defaults(project_id, db)
    return ApiResponse(
        data=VoiceService.to_response(voice, def_male_id, def_female_id),
        message="Voice retrieved successfully",
    )


@router.patch("/{voice_id}", response_model=ApiResponse[VoiceResponseSchema])
async def update_voice(
    voice_id: str,
    name: str | None = Form(None),
    gender: str | None = Form(None),
    is_global: bool | None = Form(None),
    reference_text: str | None = Form(None),
    description: str | None = Form(None),
    default_seed: int | None = Form(None),
    clear_default_seed: bool = Form(False),
    avatar_file: UploadFile | None = File(None),
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ApiResponse[VoiceResponseSchema]:
    """Update metadata, scope, transcript, seed, or avatar of a voice."""
    voice = await VoiceService.update_voice(
        voice_id=voice_id,
        user_id=current_user.id,
        name=name,
        gender=gender,
        is_global=is_global,
        reference_text=reference_text,
        description=description,
        default_seed=default_seed,
        clear_default_seed=clear_default_seed,
        avatar_file=avatar_file,
        db=db,
    )
    return ApiResponse(
        data=VoiceService.to_response(voice),
        message=f"Voice '{voice.name}' updated successfully",
    )


@router.delete("/{voice_id}", response_model=ApiResponse[dict[str, Any]])
async def delete_voice(
    voice_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ApiResponse[dict[str, Any]]:
    """Delete a custom voice and its associated storage assets."""
    await VoiceService.delete_voice(voice_id, current_user.id, db)
    return ApiResponse(
        data={"deleted_id": voice_id},
        message="Voice deleted successfully",
    )


@router.post("/{voice_id}/make-default", response_model=ApiResponse[MakeDefaultVoiceResponseSchema])
async def make_voice_default(
    voice_id: str,
    project_id: str = Query(..., description="Project ID to set voice default on"),
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ApiResponse[MakeDefaultVoiceResponseSchema]:
    """Set or toggle this voice as the default male or female voice for a project."""
    res = await VoiceService.make_default(
        voice_id=voice_id,
        project_id=project_id,
        user_id=current_user.id,
        db=db,
    )
    return ApiResponse(
        data=res,
        message=res.message,
    )


@router.get("/storage/{key:path}")
async def get_stored_voice_file(key: str) -> FileResponse:
    """Serve locally cached audio or avatar file when running in local development mode without R2."""
    local_path = AttachmentService.get_local_file_path(key, allowed_prefixes=("voices/",))
    if not local_path.is_file():
        raise NotFoundError("Voice asset not found in storage")
    return FileResponse(local_path)
