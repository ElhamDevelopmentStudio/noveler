from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.user import UserModel
from app.schemas.character import (
    CharacterAliasSuggestionSchema,
    CharacterCreateSchema,
    CharacterLinesResponse,
    CharacterListResponse,
    CharacterMergePreviewResponse,
    CharacterMergeSchema,
    CharacterResponseSchema,
    CharacterUpdateSchema,
)
from app.services.background_jobs import BackgroundJobService
from app.services.character import CharacterService
from app.services.project import ProjectService
from fastapi import APIRouter, Depends, Query, Response, status
from novelova_core.models import ApiResponse
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter()


@router.get(
    "/projects/{project_id}/characters",
    response_model=ApiResponse[CharacterListResponse],
    summary="List characters for project",
)
async def list_project_characters(
    project_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: UserModel = Depends(get_current_user),
):
    chars = await CharacterService.get_project_characters(project_id, db)
    if not chars:
        chars = await CharacterService.sync_characters_from_segments(project_id, db)
    resp_chars = [CharacterResponseSchema.model_validate(c) for c in chars]
    unassigned = sum(1 for c in resp_chars if not c.assigned_voice_id)

    return ApiResponse(
        success=True,
        data=CharacterListResponse(
            characters=resp_chars,
            total=len(resp_chars),
            unassigned_count=unassigned,
        ),
    )


@router.post(
    "/projects/{project_id}/characters",
    response_model=ApiResponse[CharacterResponseSchema],
    summary="Create character for project",
)
async def create_character(
    project_id: str,
    dto: CharacterCreateSchema,
    db: AsyncSession = Depends(get_db),
    current_user: UserModel = Depends(get_current_user),
):
    char = await CharacterService.create_character(project_id, dto, db)
    return ApiResponse(
        success=True,
        data=CharacterResponseSchema.model_validate(char),
        message=f"Character '{char.name}' created",
    )


@router.put(
    "/projects/{project_id}/characters/{character_id}",
    response_model=ApiResponse[CharacterResponseSchema],
    summary="Update character or override name with alias propagation",
)
@router.patch(
    "/projects/{project_id}/characters/{character_id}",
    response_model=ApiResponse[CharacterResponseSchema],
    summary="Update character (patch) or override name with alias propagation",
)
async def update_character(
    project_id: str,
    character_id: str,
    dto: CharacterUpdateSchema,
    db: AsyncSession = Depends(get_db),
    current_user: UserModel = Depends(get_current_user),
):
    char = await CharacterService.update_character(project_id, character_id, dto, db)
    return ApiResponse(
        success=True,
        data=CharacterResponseSchema.model_validate(char),
        message=f"Character '{char.name}' updated",
    )


@router.delete(
    "/projects/{project_id}/characters/{character_id}",
    response_model=ApiResponse[None],
    summary="Delete character from project",
)
async def delete_character(
    project_id: str,
    character_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: UserModel = Depends(get_current_user),
):
    await CharacterService.delete_character(project_id, character_id, db)
    return ApiResponse(
        success=True,
        data=None,
        message="Character deleted successfully",
    )


@router.post(
    "/projects/{project_id}/characters/set-defaults-by-gender",
    response_model=ApiResponse[list[CharacterResponseSchema]],
    summary="Assign default voices based on inferred gender",
)
async def set_defaults_by_gender(
    project_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: UserModel = Depends(get_current_user),
):
    chars = await CharacterService.set_defaults_by_gender(project_id, db)
    return ApiResponse(
        success=True,
        data=[CharacterResponseSchema.model_validate(c) for c in chars],
        message="Default voices assigned by inferred gender",
    )


@router.post(
    "/projects/{project_id}/characters/reset-all",
    response_model=ApiResponse[list[CharacterResponseSchema]],
    summary="Reset all voice casting for project",
)
async def reset_all_cast(
    project_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: UserModel = Depends(get_current_user),
):
    chars = await CharacterService.reset_all_cast(project_id, db)
    return ApiResponse(
        success=True,
        data=[CharacterResponseSchema.model_validate(c) for c in chars],
        message="Voice casting reset for all characters",
    )


@router.post(
    "/projects/{project_id}/characters/sync",
    response_model=ApiResponse[list[CharacterResponseSchema] | dict],
    summary="Sync and aggregate characters from parsed dialogue segments",
)
async def sync_characters(
    project_id: str,
    background: bool = Query(default=False, description="Run character sync asynchronously"),
    response: Response = None,
    db: AsyncSession = Depends(get_db),
    current_user: UserModel = Depends(get_current_user),
):
    if background:
        project = await ProjectService.get_project_by_id(project_id, db)
        job = await BackgroundJobService.enqueue(
            user_id=current_user.id,
            project_id=project_id,
            job_type="characters_sync",
            title=f"Syncing characters: {project.title}",
            db=db,
            initial_step="Queued character sync...",
        )
        if response:
            response.status_code = status.HTTP_202_ACCEPTED
        return ApiResponse(
            success=True,
            data=BackgroundJobService.serialize_background_job(job, project_title=project.title),
            message="Character sync queued in background",
        )

    chars = await CharacterService.sync_characters_from_segments(project_id, db)
    return ApiResponse(
        success=True,
        data=[CharacterResponseSchema.model_validate(c) for c in chars],
        message=f"Synced {len(chars)} characters from dialogue segments",
    )


@router.post(
    "/projects/{project_id}/characters/merge",
    response_model=ApiResponse[CharacterResponseSchema | dict],
    summary="Merge redundant character into canonical character",
)
async def merge_characters(
    project_id: str,
    payload: CharacterMergeSchema,
    background: bool = Query(default=False, description="Run character merge asynchronously"),
    response: Response = None,
    db: AsyncSession = Depends(get_db),
    current_user: UserModel = Depends(get_current_user),
):
    if background:
        project = await ProjectService.get_project_by_id(project_id, db)
        job = await BackgroundJobService.enqueue(
            user_id=current_user.id,
            project_id=project_id,
            job_type="characters_merge",
            title=f"Merging characters: {project.title}",
            db=db,
            payload=payload.model_dump(),
            initial_step="Queued character merge...",
        )
        if response:
            response.status_code = status.HTTP_202_ACCEPTED
        return ApiResponse(
            success=True,
            data=BackgroundJobService.serialize_background_job(job, project_title=project.title),
            message="Character merge queued in background",
        )

    char = await CharacterService.merge_characters(project_id, payload, db)
    return ApiResponse(
        success=True,
        data=CharacterResponseSchema.model_validate(char),
        message=f"Merged character into '{char.name}'",
    )


@router.get(
    "/projects/{project_id}/characters/merge-preview",
    response_model=ApiResponse[CharacterMergePreviewResponse],
    summary="Preview character merge impact, affected segments, and chapters",
)
async def preview_character_merge(
    project_id: str,
    source_character_id: str = Query(..., description="ID of source character to merge from"),
    target_character_id: str | None = Query(
        default=None, description="Optional ID of target character to merge into"
    ),
    db: AsyncSession = Depends(get_db),
    current_user: UserModel = Depends(get_current_user),
):
    data = await CharacterService.get_merge_preview(
        project_id=project_id,
        source_character_id=source_character_id,
        target_character_id=target_character_id,
        db=db,
    )
    return ApiResponse(
        success=True,
        data=data,
        message="Merge preview generated successfully",
    )


@router.get(
    "/projects/{project_id}/characters/alias-suggestions",
    response_model=ApiResponse[list[CharacterAliasSuggestionSchema]],
    summary="Get detected character alias merge candidates",
)
async def get_alias_suggestions(
    project_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: UserModel = Depends(get_current_user),
):
    suggestions = await CharacterService.get_alias_suggestions(project_id, db)
    return ApiResponse(
        success=True,
        data=suggestions,
        message=f"Found {len(suggestions)} alias suggestions",
    )


@router.get(
    "/projects/{project_id}/characters/{character_id}/lines",
    response_model=ApiResponse[CharacterLinesResponse],
    summary="Get all dialogue lines and audio takes read by a specific character",
)
async def get_character_lines(
    project_id: str,
    character_id: str,
    limit: int = Query(default=200, ge=1, le=1000, description="Max lines to return"),
    offset: int = Query(default=0, ge=0, description="Offset for pagination"),
    db: AsyncSession = Depends(get_db),
    current_user: UserModel = Depends(get_current_user),
):
    data = await CharacterService.get_character_lines(
        project_id=project_id,
        character_id=character_id,
        db=db,
        limit=limit,
        offset=offset,
    )
    return ApiResponse(
        success=True,
        data=data,
        message=f"Retrieved {len(data.lines)} lines for character '{data.character_name}'",
    )
