import json
from typing import Any

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.user import UserModel
from app.schemas.sfx import (
    ApplyFoleyResponseSchema,
    ApplyFoleySchema,
    AutoSfxCueRequestSchema,
    AutoSfxCueResponseSchema,
    ScanFoleyOccurrencesSchema,
    ScanFoleyResponseSchema,
    SfxCueJobListResponse,
    SfxCueJobResponseSchema,
    SFXListResponse,
    SFXResponseSchema,
)
from app.services.attachment import AttachmentService
from app.services.sfx import SFXService
from app.services.sfx_cueing import AutoSfxCueingService
from fastapi import APIRouter, Depends, File, Form, Query, Response, UploadFile
from fastapi.responses import FileResponse
from novelova_core.exceptions import NotFoundError
from novelova_core.models import ApiResponse
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter()


def _parse_triggers(raw: str | None) -> list[str] | None:
    if raw is None:
        return None
    raw_str = raw.strip()
    if not raw_str:
        return []
    try:
        loaded = json.loads(raw_str)
        if isinstance(loaded, list):
            return [str(x).strip() for x in loaded if str(x).strip()]
    except Exception:
        pass
    return [t.strip() for t in raw_str.split(",") if t.strip()]


@router.get("", response_model=ApiResponse[SFXListResponse])
async def list_sfx(
    project_id: str | None = Query(
        None, description="Project ID to include local project sounds alongside global sounds"
    ),
    category: str | None = Query(None, description="Filter by category ('foley' or 'atmosphere')"),
    status: str = Query("bank", description="Filter by status ('bank', 'draft', or 'all')"),
    favorite_only: bool = Query(False, description="Return only favorited sounds"),
    looping_only: bool = Query(False, description="Return only seamlessly looping sounds"),
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ApiResponse[SFXListResponse]:
    """Retrieve sound effects belonging to the authenticated user."""
    effective_status = None if (status == "all" or favorite_only) else status
    items = await SFXService.list_sfx(
        user_id=current_user.id,
        project_id=project_id,
        category=category,
        db=db,
        status=effective_status,
        favorite_only=favorite_only,
        looping_only=looping_only,
    )
    res_items = [SFXService.to_response(item) for item in items]
    return ApiResponse(
        data=SFXListResponse(items=res_items, total=len(res_items)),
        message="Sound effects retrieved successfully",
    )


@router.post("", response_model=ApiResponse[SFXResponseSchema])
async def create_sfx(
    name: str = Form(..., description="Display label for the sound effect"),
    category: str = Form(
        "foley", description="'foley' for spot cue sounds, 'atmosphere' for ambient tracks"
    ),
    is_global: bool = Form(True, description="True if available across all projects"),
    project_id: str | None = Form(
        None, description="Optional project ID if scoped to a single project"
    ),
    default_volume: float = Form(
        1.0, description="Default playback volume multiplier (0.0 to 1.0)"
    ),
    triggers: str | None = Form(
        None, description="JSON array or comma-separated list of trigger sound cues"
    ),
    audio_file: UploadFile = File(..., description="Audio file (.wav, .mp3, .m4a, .ogg, .flac)"),
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ApiResponse[SFXResponseSchema]:
    """Upload a new sound effect item."""
    parsed_triggers = _parse_triggers(triggers) or []
    item = await SFXService.create_sfx(
        user_id=current_user.id,
        name=name,
        audio_file=audio_file,
        category=category,
        is_global=is_global,
        project_id=project_id,
        default_volume=default_volume,
        triggers=parsed_triggers,
        db=db,
    )
    return ApiResponse(
        data=SFXService.to_response(item),
        message=f"Sound effect '{item.name}' created successfully",
    )


@router.get("/{sfx_id}/audio-bytes")
async def get_sfx_audio_bytes(
    sfx_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Stream raw SFX/Atmosphere audio bytes for CORS-safe Tone.js multi-track mixing in Studio."""
    import asyncio

    from app.core.config import settings
    from app.core.storage import get_s3_client
    from fastapi.responses import Response

    item = await SFXService.get_sfx_by_id(sfx_id, current_user.id, db)
    key = (item.audio_storage_key or "").strip()
    if not key:
        raise NotFoundError(f"Sound effect '{sfx_id}' has no audio asset")

    ext = key.lower().rsplit(".", 1)[-1] if "." in key else "wav"
    media_type = {
        "mp3": "audio/mpeg",
        "ogg": "audio/ogg",
        "m4a": "audio/mp4",
        "flac": "audio/flac",
    }.get(ext, "audio/wav")

    s3 = get_s3_client()
    if s3:
        try:
            obj = await asyncio.to_thread(s3.get_object, Bucket=settings.R2_BUCKET, Key=key)
            data = await asyncio.to_thread(obj["Body"].read)
            if data:
                return Response(
                    content=data,
                    media_type=media_type,
                    headers={"Cache-Control": "private, max-age=3600"},
                )
        except Exception:
            pass

    local_path = AttachmentService.get_local_file_path(key, allowed_prefixes=("sfx/",))
    if local_path.is_file():
        return FileResponse(local_path, media_type=media_type)

    raise NotFoundError(f"Audio bytes for sound effect '{sfx_id}' could not be retrieved")


@router.get("/{sfx_id}", response_model=ApiResponse[SFXResponseSchema])
async def get_sfx(
    sfx_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ApiResponse[SFXResponseSchema]:
    """Retrieve details of a specific sound effect item."""
    item = await SFXService.get_sfx_by_id(sfx_id, current_user.id, db)
    return ApiResponse(
        data=SFXService.to_response(item),
        message="Sound effect retrieved successfully",
    )


@router.patch("/{sfx_id}", response_model=ApiResponse[SFXResponseSchema])
async def update_sfx(
    sfx_id: str,
    name: str | None = Form(None),
    category: str | None = Form(None),
    is_global: bool | None = Form(None),
    default_volume: float | None = Form(None),
    triggers: str | None = Form(None),
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ApiResponse[SFXResponseSchema]:
    """Update metadata, category, scope, triggers, or default volume of an SFX item."""
    parsed_triggers = _parse_triggers(triggers)
    item = await SFXService.update_sfx(
        sfx_id=sfx_id,
        user_id=current_user.id,
        name=name,
        category=category,
        is_global=is_global,
        default_volume=default_volume,
        triggers=parsed_triggers,
        db=db,
    )
    return ApiResponse(
        data=SFXService.to_response(item),
        message=f"Sound effect '{item.name}' updated successfully",
    )


@router.post("/{sfx_id}/favorite", response_model=ApiResponse[SFXResponseSchema])
async def toggle_sfx_favorite(
    sfx_id: str,
    value: bool | None = Query(None, description="Optional explicit boolean; toggles when omitted"),
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ApiResponse[SFXResponseSchema]:
    """Toggle or set favorite status on a sound effect."""
    item = await SFXService.toggle_favorite(sfx_id, current_user.id, db, value=value)
    return ApiResponse(
        data=SFXService.to_response(item),
        message="Added to Favorites" if item.is_favorite else "Removed from Favorites",
    )


@router.post("/{sfx_id}/publish", response_model=ApiResponse[SFXResponseSchema])
async def publish_sfx_draft(
    sfx_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ApiResponse[SFXResponseSchema]:
    """Promote a Sound Effects Studio draft into the main Sound Bank."""
    item = await SFXService.publish_draft(sfx_id, current_user.id, db)
    return ApiResponse(
        data=SFXService.to_response(item),
        message=f"'{item.name}' moved to Sound Bank",
    )


@router.delete("/{sfx_id}", response_model=ApiResponse[dict[str, Any]])
async def delete_sfx(
    sfx_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ApiResponse[dict[str, Any]]:
    """Delete a sound effect item and its associated storage assets."""
    await SFXService.delete_sfx(sfx_id, current_user.id, db)
    return ApiResponse(
        data={"deleted_id": sfx_id},
        message="Sound effect deleted successfully",
    )


@router.post("/{sfx_id}/scan", response_model=ApiResponse[ScanFoleyResponseSchema | dict])
async def scan_foley_occurrences(
    sfx_id: str,
    payload: ScanFoleyOccurrencesSchema,
    project_id: str = Query(..., description="Project ID to scan"),
    background: bool = Query(default=False, description="Run Foley scan asynchronously"),
    response: Response = None,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ApiResponse[ScanFoleyResponseSchema | dict]:
    """Scan novel segments for trigger words matching this Foley sound."""
    if background:
        from app.services.background_jobs import BackgroundJobService
        from app.services.project import ProjectService
        from fastapi import status as http_status

        project = await ProjectService.get_project_by_id(project_id, db)
        job = await BackgroundJobService.enqueue(
            user_id=current_user.id,
            project_id=project_id,
            job_type="foley_scan",
            title=f"Scanning Foley triggers: {project.title}",
            db=db,
            payload={
                "sfx_id": sfx_id,
                "triggers": payload.triggers,
                "chapter_ids": payload.chapter_ids,
            },
            initial_step="Queued Foley trigger scan...",
        )
        if response:
            response.status_code = http_status.HTTP_202_ACCEPTED
        return ApiResponse(
            data=BackgroundJobService.serialize_background_job(job, project_title=project.title),
            message="Foley scan queued in background",
        )

    res = await SFXService.scan_foley_occurrences(
        sfx_id=sfx_id,
        project_id=project_id,
        user_id=current_user.id,
        triggers=payload.triggers,
        chapter_ids=payload.chapter_ids,
        db=db,
    )
    return ApiResponse(
        data=res,
        message=f"Found {res.total_matches} occurrences in project",
    )


@router.post("/{sfx_id}/apply", response_model=ApiResponse[ApplyFoleyResponseSchema | dict])
async def apply_foley_to_novel(
    sfx_id: str,
    payload: ApplyFoleySchema,
    project_id: str = Query(..., description="Project ID to apply sound effect"),
    background: bool = Query(default=False, description="Apply Foley cues asynchronously"),
    response: Response = None,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ApiResponse[ApplyFoleyResponseSchema | dict]:
    """Apply Foley sound effect to chosen segments or all matching trigger lines."""
    if background:
        from app.services.background_jobs import BackgroundJobService
        from app.services.project import ProjectService
        from fastapi import status as http_status

        project = await ProjectService.get_project_by_id(project_id, db)
        job = await BackgroundJobService.enqueue(
            user_id=current_user.id,
            project_id=project_id,
            job_type="foley_apply",
            title=f"Applying Foley cues: {project.title}",
            db=db,
            payload={
                "sfx_id": sfx_id,
                "action": payload.action,
                "targets": payload.targets,
                "triggers": payload.triggers,
                "volume": payload.volume,
            },
            initial_step="Queued Foley application...",
        )
        if response:
            response.status_code = http_status.HTTP_202_ACCEPTED
        return ApiResponse(
            data=BackgroundJobService.serialize_background_job(job, project_title=project.title),
            message="Foley application queued in background",
        )

    res = await SFXService.apply_foley_to_novel(
        sfx_id=sfx_id,
        project_id=project_id,
        user_id=current_user.id,
        action=payload.action,
        targets=payload.targets,
        triggers=payload.triggers,
        volume=payload.volume,
        db=db,
    )
    return ApiResponse(
        data=res,
        message=res.message,
    )


@router.post(
    "/projects/{project_id}/auto-cue", response_model=ApiResponse[AutoSfxCueResponseSchema]
)
async def auto_cue_sfx_for_project(
    project_id: str,
    payload: AutoSfxCueRequestSchema,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ApiResponse[AutoSfxCueResponseSchema]:
    """Use LLM to suggest or apply Foley SFX cues and Atmosphere spans from the user's SFX library."""
    res = await AutoSfxCueingService.auto_cue_chapters(
        project_id=project_id,
        user_id=current_user.id,
        chapter_ids=payload.chapter_ids,
        dry_run=payload.dry_run,
        include_foley=payload.include_foley,
        include_atmosphere=payload.include_atmosphere,
        propose_missing_assets=payload.propose_missing_assets,
        db=db,
    )
    return ApiResponse(
        data=AutoSfxCueResponseSchema(**res),
        message=res["message"],
    )


@router.post(
    "/projects/{project_id}/auto-cue/jobs",
    response_model=ApiResponse[SfxCueJobResponseSchema],
    status_code=202,
)
async def create_auto_sfx_cue_job(
    project_id: str,
    payload: AutoSfxCueRequestSchema,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ApiResponse[SfxCueJobResponseSchema]:
    """Launch a persisted async SFX & Atmosphere script scan job (returns immediately with job ID)."""
    job = await AutoSfxCueingService.start_auto_cue_job(
        project_id=project_id,
        user_id=current_user.id,
        chapter_ids=payload.chapter_ids,
        include_foley=payload.include_foley,
        include_atmosphere=payload.include_atmosphere,
        propose_missing_assets=payload.propose_missing_assets,
        db=db,
    )
    return ApiResponse(
        data=SfxCueJobResponseSchema.model_validate(job),
        message=f"SFX scan job enqueued for {job.total_chapters} chapter(s)",
    )


@router.get("/auto-cue/jobs/{job_id}", response_model=ApiResponse[SfxCueJobResponseSchema])
async def get_auto_sfx_cue_job(
    job_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ApiResponse[SfxCueJobResponseSchema]:
    """Poll live status, progress, and completed review plan for an async SFX scan job."""
    job = await AutoSfxCueingService.get_cue_job(job_id=job_id, user_id=current_user.id, db=db)
    return ApiResponse(
        data=SfxCueJobResponseSchema.model_validate(job),
        message="SFX scan job retrieved",
    )


@router.get(
    "/projects/{project_id}/auto-cue/jobs",
    response_model=ApiResponse[SfxCueJobListResponse],
)
async def list_project_auto_sfx_cue_jobs(
    project_id: str,
    limit: int = Query(default=20, ge=1, le=100),
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ApiResponse[SfxCueJobListResponse]:
    """List recent async SFX scan jobs for a project."""
    jobs = await AutoSfxCueingService.list_project_cue_jobs(
        project_id=project_id,
        user_id=current_user.id,
        db=db,
        limit=limit,
    )
    items = [SfxCueJobResponseSchema.model_validate(j) for j in jobs]
    return ApiResponse(
        data=SfxCueJobListResponse(jobs=items, total=len(items)),
        message="SFX scan jobs retrieved",
    )


@router.get("/storage/{key:path}")
async def get_stored_sfx_file(key: str) -> FileResponse:
    """Serve locally cached audio file when running in local development mode without R2."""
    local_path = AttachmentService.get_local_file_path(key, allowed_prefixes=("sfx/",))
    if not local_path.is_file():
        raise NotFoundError("Sound effect asset not found in storage")
    return FileResponse(local_path)
