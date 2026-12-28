from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.chapter import ChapterModel
from app.models.user import UserModel
from app.schemas.audio_packaging import (
    CreatePackagingJobRequest,
    ExportStemsRequest,
    PackageChaptersRequest,
    PackagePreviewResponse,
    PackagingJobListResponse,
    PackagingJobResponse,
)
from app.schemas.chapter import (
    BatchAtmosphereSchema,
    BatchAudioStatusResponse,
    CancelBatchAudioResponse,
    ChapterAudioStreamResponse,
    ChapterCreateSchema,
    ChapterCursorPageResponse,
    ChapterDetailResponse,
    ChapterGenerateAudioResponse,
    ChapterGenerateAudioSchema,
    ChapterPreflightAudioRequest,
    ChapterPreflightAudioResponse,
    ChapterReorderSchema,
    ChapterSummaryResponse,
    ChapterTextSaveSchema,
    ChapterUpdateSchema,
    ExtendProjectOptionsSchema,
    ExtendProjectPreviewResponse,
    ExtendProjectResponse,
    FormatScriptResponse,
    FormatScriptSchema,
    GenerateBatchAudioResponse,
    GenerateBatchAudioSchema,
    ParseOptionsSchema,
    ParseResponse,
    PrepareWorkerJobResponse,
    PrepareWorkerJobSchema,
    ScriptSegmentBatchMergeSchema,
    ScriptSegmentMergeSchema,
    ScriptSegmentResponse,
    ScriptSegmentSplitSchema,
    ScriptSegmentUpdateSchema,
    SegmentRegenerateAudioResponse,
    SegmentRegenerateAudioSchema,
    SegmentTakeEditHistoryResponse,
    SegmentTakeEditRevisionCreateSchema,
    SegmentTakeListResponse,
    SegmentTakeResponse,
    VerifyChapterTakesResponse,
    VerifyChapterTakesSchema,
)
from app.schemas.parse_job import ParseJobResponse
from app.schemas.project import (
    ProjectArchivePreviewResponse,
    ProjectCreate,
    ProjectListResponse,
    ProjectResponse,
    ProjectSettingsUpdate,
    ProjectUpdate,
    RawContentResponse,
    UrlImportRequest,
    UrlImportResponse,
)
from app.schemas.telegram import (
    TelegramSendBatchRequest,
    TelegramSendBatchResponse,
    TelegramSendChapterRequest,
    TelegramSendChapterResponse,
)
from app.services.audio_packaging import AudioPackagingService
from app.services.background_jobs import BackgroundJobService
from app.services.chapter import ChapterService
from app.services.gdrive_vault import GoogleDriveVaultService
from app.services.kaggle_worker import presign_r2_url_or_key
from app.services.parse_job import ParseJobService
from app.services.project import ProjectService
from app.services.project_archive import ProjectArchiveService
from fastapi import (
    APIRouter,
    Body,
    Depends,
    File,
    Form,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)
from fastapi.responses import FileResponse, RedirectResponse, StreamingResponse
from novelova_core.exceptions import NotFoundError
from novelova_core.models import ApiResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

router = APIRouter()


@router.get("", response_model=ApiResponse[ProjectListResponse])
async def list_projects(
    search: str | None = Query(default=None, description="Search by title or author"),
    status_filter: str | None = Query(default=None, alias="status", description="Filter by status"),
    rating: int | None = Query(
        default=None, ge=0, le=5, description="Exact star rating (1-5), or 0 for unrated"
    ),
    min_rating: int | None = Query(
        default=None, ge=1, le=5, description="Minimum star rating (1-5)"
    ),
    max_rating: int | None = Query(
        default=None, ge=1, le=5, description="Maximum star rating (1-5)"
    ),
    sort_by: str = Query(
        default="updated_at",
        description="Sort field: updated_at, created_at, title, author, rating",
    ),
    sort_order: str = Query(default="desc", description="Sort order: asc, desc"),
    page: int = Query(default=1, ge=1, description="Page number"),
    page_size: int = Query(default=50, ge=1, le=100, description="Items per page"),
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Retrieve list of projects with filter counts and pagination."""
    data = await ProjectService.list_projects(
        db=db,
        current_user=current_user,
        search=search,
        status=status_filter,
        rating=rating,
        min_rating=min_rating,
        max_rating=max_rating,
        sort_by=sort_by,
        sort_order=sort_order,
        page=page,
        page_size=page_size,
    )
    return ApiResponse(
        data=data,
        message="Projects retrieved successfully",
    )


@router.post("", response_model=ApiResponse[ProjectResponse], status_code=status.HTTP_201_CREATED)
async def create_project(
    payload: ProjectCreate,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Create a new project with optional manuscript and thumbnail."""
    project = await ProjectService.create_project(
        payload=payload,
        current_user=current_user,
        db=db,
    )
    return ApiResponse(
        data=ProjectService.project_to_response(project),
        message="Project created successfully",
    )


@router.get("/{project_id}", response_model=ApiResponse[ProjectResponse])
async def get_project(
    project_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Retrieve details for a single project."""
    project = await ProjectService.get_project_by_id(project_id, db)
    return ApiResponse(
        data=ProjectService.project_to_response(project),
        message="Project retrieved successfully",
    )


@router.put("/{project_id}", response_model=ApiResponse[ProjectResponse])
@router.patch("/{project_id}", response_model=ApiResponse[ProjectResponse])
async def update_project(
    project_id: str,
    payload: ProjectUpdate,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Update project details or attachments."""
    project = await ProjectService.update_project(
        project_id=project_id,
        payload=payload,
        db=db,
    )
    return ApiResponse(
        data=ProjectService.project_to_response(project),
        message="Project updated successfully",
    )


@router.patch("/{project_id}/settings", response_model=ApiResponse[ProjectResponse])
async def update_project_settings(
    project_id: str,
    payload: ProjectSettingsUpdate,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Update project settings such as paralinguistic tag toggles and audio pacing defaults."""
    from app.core.audio_pacing import normalize_audio_pacing

    project = await ProjectService.get_project_by_id(project_id, db)
    current_settings = dict(project.settings or {})
    if payload.paralinguistic_tags_enabled is not None:
        current_settings["paralinguistic_tags_enabled"] = payload.paralinguistic_tags_enabled
    if payload.active_paralinguistic_tags is not None:
        active = dict(current_settings.get("active_paralinguistic_tags", {}))
        active.update(payload.active_paralinguistic_tags)
        current_settings["active_paralinguistic_tags"] = active
    if payload.audio_pacing is not None:
        existing_pacing = normalize_audio_pacing(current_settings.get("audio_pacing"))
        pacing_updates = payload.audio_pacing.model_dump(exclude_none=True)
        existing_pacing.update(pacing_updates)
        current_settings["audio_pacing"] = normalize_audio_pacing(existing_pacing)
    if payload.extract_continuity_facts_on_tag is not None:
        current_settings["extract_continuity_facts_on_tag"] = (
            payload.extract_continuity_facts_on_tag
        )
    project.settings = current_settings
    await db.commit()
    await db.refresh(project)
    return ApiResponse(
        data=ProjectService.project_to_response(project),
        message="Project settings updated successfully",
    )


@router.delete(
    "/{project_id}",
    response_model=ApiResponse[dict],
    status_code=status.HTTP_202_ACCEPTED,
)
async def delete_project(
    project_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Queue asynchronous background deletion of a project and all its content."""
    result = await ProjectService.enqueue_delete_project(project_id, db, user_id=current_user.id)
    return ApiResponse(
        data=result,
        message="Project deletion queued in background",
    )


@router.get("/{project_id}/export")
async def export_project_raw(
    project_id: str,
    background: bool = Query(default=False, description="Run export asynchronously in background"),
    response: Response = None,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Export raw project archive containing LLM system prompt context,
    dramatis personae, pronunciation glossary, chapter scripts (.md / .jsonl),
    concatenated full script, and original manuscript attachment.
    """
    if background:
        project = await ProjectService.get_project_by_id(project_id, db)
        job = await BackgroundJobService.enqueue(
            user_id=current_user.id,
            project_id=project_id,
            job_type="project_export_raw",
            title=f"Exporting LLM context: {project.title}",
            db=db,
            initial_step="Queued raw context export...",
        )
        if response:
            response.status_code = status.HTTP_202_ACCEPTED
        return ApiResponse(
            data=BackgroundJobService.serialize_background_job(job, project_title=project.title),
            message="Raw project export queued in background",
        )

    zip_buf, archive_name = await ProjectService.export_project_archive(project_id, db)
    return StreamingResponse(
        zip_buf,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{archive_name}"',
            "Access-Control-Expose-Headers": "Content-Disposition",
        },
    )


@router.post(
    "/{project_id}/parse",
    response_model=ApiResponse[ParseResponse | ParseJobResponse],
    summary="Parse manuscript into chapters and segments",
)
async def parse_project(
    project_id: str,
    payload: ParseOptionsSchema = ParseOptionsSchema(),
    background: bool = Query(
        default=False, description="Run parsing asynchronously in background queue"
    ),
    response: Response = None,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Parse manuscript into chapters and segments.
    When background=True, enqueues as an asynchronous job and returns HTTP 202 Accepted.
    """
    if background:
        if response:
            response.status_code = status.HTTP_202_ACCEPTED
        job = await ParseJobService.start_parse_job(project_id, payload, db)
        return ApiResponse(
            data=ParseJobResponse.model_validate(job),
            message="Manuscript parsing enqueued in background scheduler",
        )

    data = await ChapterService.parse_project(project_id, payload, db)
    return ApiResponse(
        data=data,
        message="Manuscript parsed successfully",
    )


@router.get(
    "/{project_id}/parse/status",
    response_model=ApiResponse[ParseJobResponse | None],
    summary="Get latest manuscript parse job status",
)
async def get_parse_status(
    project_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: UserModel = Depends(get_current_user),
):
    """Query real-time status and progress percentage for the project parse job."""
    job = await ParseJobService.get_latest_job(project_id, job_type="parse", db=db)
    return ApiResponse(
        data=ParseJobResponse.model_validate(job) if job else None,
        message="Parse job status retrieved",
    )


@router.post(
    "/{project_id}/format",
    response_model=ApiResponse[FormatScriptResponse | ParseJobResponse],
    summary="Format and clean existing project script segments",
)
async def format_project_script(
    project_id: str,
    payload: FormatScriptSchema = FormatScriptSchema(),
    background: bool = Query(
        default=False, description="Run formatting asynchronously in background queue"
    ),
    response: Response = None,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Format and clean existing project script segments in-place.
    When background=True, enqueues as an asynchronous job and returns HTTP 202 Accepted.
    """
    if background:
        if response:
            response.status_code = status.HTTP_202_ACCEPTED
        job = await ParseJobService.start_format_job(project_id, payload, db)
        return ApiResponse(
            data=ParseJobResponse.model_validate(job),
            message="Script formatting enqueued in background scheduler",
        )

    data = await ChapterService.format_project_script(project_id, payload, db)
    return ApiResponse(
        data=data,
        message="Script formatted successfully",
    )


@router.get(
    "/{project_id}/format/status",
    response_model=ApiResponse[ParseJobResponse | None],
    summary="Get latest script format job status",
)
async def get_format_status(
    project_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: UserModel = Depends(get_current_user),
):
    """Query real-time status and progress percentage for the project format job."""
    job = await ParseJobService.get_latest_job(project_id, job_type="format", db=db)
    return ApiResponse(
        data=ParseJobResponse.model_validate(job) if job else None,
        message="Format job status retrieved",
    )


@router.post(
    "/{project_id}/extend/preview",
    response_model=ApiResponse[ExtendProjectPreviewResponse],
    summary="Preview non-destructive novel extension chapters before committing",
)
async def preview_extend_project(
    project_id: str,
    payload: ExtendProjectOptionsSchema,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Dry-run parse of an uploaded extension file against existing chapters."""
    data = await ChapterService.preview_extend_project(project_id, payload, db)
    return ApiResponse(
        data=data,
        message="Novel extension preview computed",
    )


@router.post(
    "/{project_id}/extend",
    response_model=ApiResponse[ExtendProjectResponse | ParseJobResponse],
    summary="Non-destructively append new chapters to an existing novel",
)
async def extend_project(
    project_id: str,
    payload: ExtendProjectOptionsSchema,
    background: bool = Query(
        default=False, description="Run novel extension asynchronously in background queue"
    ),
    response: Response = None,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Append newly parsed chapters from an uploaded manuscript attachment onto an existing
    project without touching any existing chapters, segments, speaker tags, or audio takes.
    """
    if background:
        if response:
            response.status_code = status.HTTP_202_ACCEPTED
        job = await ParseJobService.start_extend_job(project_id, payload, db)
        return ApiResponse(
            data=ParseJobResponse.model_validate(job),
            message="Novel extension enqueued in background queue",
        )

    data = await ChapterService.extend_project(project_id, payload, db)
    return ApiResponse(
        data=data,
        message=data.message,
    )


@router.get(
    "/{project_id}/extend/status",
    response_model=ApiResponse[ParseJobResponse | None],
    summary="Get latest novel extension background job status",
)
async def get_extend_status(
    project_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: UserModel = Depends(get_current_user),
):
    """Query real-time status and progress percentage for the project extend job."""
    job = await ParseJobService.get_latest_job(project_id, job_type="extend", db=db)
    return ApiResponse(
        data=ParseJobResponse.model_validate(job) if job else None,
        message="Extend job status retrieved",
    )


@router.get(
    "/{project_id}/chapters",
    response_model=ApiResponse[list[ChapterSummaryResponse] | ChapterCursorPageResponse],
    summary="Get list of chapters for a project with optional cursor pagination",
)
async def get_project_chapters(
    project_id: str,
    cursor: int | None = Query(
        default=None, description="Cursor for keyset pagination (order_index)"
    ),
    limit: int = Query(default=50, ge=1, le=200, description="Items per page"),
    direction: str = Query(default="forward", description="Sort direction: forward or backward"),
    search: str | None = Query(
        default=None, description="Filter chapters by title or chapter number"
    ),
    paginated: bool = Query(default=False, description="Return cursor paginated response"),
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Get list of chapters for a project with optional keyset cursor pagination."""
    chapters = await ChapterService.get_project_chapters(
        project_id=project_id,
        db=db,
        cursor=cursor,
        limit=limit,
        direction=direction,
        search=search,
        paginated=paginated,
    )
    return ApiResponse(
        data=chapters,
        message="Chapters retrieved successfully",
    )


@router.get(
    "/{project_id}/chapters/{chapter_id}", response_model=ApiResponse[ChapterDetailResponse]
)
async def get_chapter_detail(
    project_id: str,
    chapter_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Get single chapter details with script segments."""
    data = await ChapterService.get_chapter_detail(project_id, chapter_id, db)
    return ApiResponse(
        data=data,
        message="Chapter details retrieved successfully",
    )


@router.post(
    "/{project_id}/chapters",
    response_model=ApiResponse[ChapterDetailResponse],
    status_code=status.HTTP_201_CREATED,
)
async def create_chapter(
    project_id: str,
    payload: ChapterCreateSchema = ChapterCreateSchema(),
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Create a new chapter in the project."""
    data = await ChapterService.create_chapter(project_id, payload, db)
    return ApiResponse(
        data=data,
        message="Chapter created successfully",
    )


@router.patch(
    "/{project_id}/chapters/reorder",
    response_model=ApiResponse[list[ChapterSummaryResponse]],
)
async def reorder_chapters(
    project_id: str,
    payload: ChapterReorderSchema,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Reorder chapters in the project."""
    data = await ChapterService.reorder_chapters(project_id, payload, db)
    return ApiResponse(
        data=data,
        message="Chapters reordered successfully",
    )


@router.patch(
    "/{project_id}/chapters/{chapter_id}",
    response_model=ApiResponse[ChapterDetailResponse],
)
async def update_chapter(
    project_id: str,
    chapter_id: str,
    payload: ChapterUpdateSchema,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Update chapter metadata (e.g. title)."""
    data = await ChapterService.update_chapter(project_id, chapter_id, payload, db)
    return ApiResponse(
        data=data,
        message="Chapter updated successfully",
    )


@router.delete(
    "/{project_id}/chapters/{chapter_id}",
    response_model=ApiResponse[None],
)
async def delete_chapter(
    project_id: str,
    chapter_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Delete a chapter."""
    await ChapterService.delete_chapter(project_id, chapter_id, db)
    return ApiResponse(
        data=None,
        message="Chapter deleted successfully",
    )


@router.post(
    "/{project_id}/chapters/{chapter_id}/text",
    response_model=ApiResponse[ChapterDetailResponse],
)
async def save_chapter_text(
    project_id: str,
    chapter_id: str,
    payload: ChapterTextSaveSchema,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Save/update chapter text content directly into script segments."""
    data = await ChapterService.save_chapter_text(project_id, chapter_id, payload, db)
    return ApiResponse(
        data=data,
        message="Chapter text saved successfully",
    )


@router.get(
    "/{project_id}/chapters/{chapter_id}/audio-stream",
    response_model=ApiResponse[ChapterAudioStreamResponse],
)
async def get_chapter_audio_stream(
    project_id: str,
    chapter_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Retrieve chapter audio stream info and timecode alignments for studio playback and karaoke sync."""
    data = await ChapterService.get_chapter_audio_stream(project_id, chapter_id, db)
    return ApiResponse(
        data=data,
        message="Chapter audio stream retrieved successfully",
    )


@router.get(
    "/{project_id}/chapters/{chapter_id}/audio-content",
)
@router.get(
    "/{project_id}/chapters/{chapter_id}/stream",
)
async def get_chapter_audio_content(
    project_id: str,
    chapter_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    """Stream chapter audio directly with HTTP Range (byte-range seeking) support.

    If the audio is vaulted in Google Drive (Solution 1), streams byte chunks
    directly from Google Drive API with 206 Partial Content. If still in R2,
    redirects to authenticated presigned R2 URL.
    """
    chapter = (
        await db.execute(
            select(ChapterModel)
            .options(defer(ChapterModel.alignment_json))
            .where(ChapterModel.id == chapter_id, ChapterModel.project_id == project_id)
        )
    ).scalar_one_or_none()
    if not chapter:
        raise NotFoundError("Chapter not found")

    # 1. Google Drive Vaulted Stream (Solution 1)
    if chapter.gdrive_file_id and GoogleDriveVaultService.is_available():
        meta = await GoogleDriveVaultService.get_file_metadata(chapter.gdrive_file_id)
        total_size = meta.get("size", 0)
        mime_type = meta.get("mimeType") or "audio/wav"

        range_header = request.headers.get("range")
        if range_header and range_header.startswith("bytes="):
            range_val = range_header[6:].strip()
            parts = range_val.split("-")
            start = int(parts[0]) if parts[0] else 0
            end = int(parts[1]) if len(parts) > 1 and parts[1] else total_size - 1

            if end >= total_size:
                end = total_size - 1

            # Limit single chunk to max 4 MB for responsive streaming
            MAX_CHUNK = 4 * 1024 * 1024
            if (end - start + 1) > MAX_CHUNK:
                end = start + MAX_CHUNK - 1

            chunk = await GoogleDriveVaultService.stream_file_chunk(
                chapter.gdrive_file_id, start, end
            )
            headers = {
                "Content-Range": f"bytes {start}-{end}/{total_size}",
                "Accept-Ranges": "bytes",
                "Content-Length": str(len(chunk)),
                "Content-Type": mime_type,
                "Cache-Control": "public, max-age=86400",
            }
            return Response(content=chunk, status_code=206, headers=headers)

        # Full content or initial chunk
        first_chunk_end = min(total_size - 1, (4 * 1024 * 1024) - 1)
        chunk = await GoogleDriveVaultService.stream_file_chunk(
            chapter.gdrive_file_id, 0, first_chunk_end
        )
        headers = {
            "Content-Range": f"bytes 0-{first_chunk_end}/{total_size}",
            "Accept-Ranges": "bytes",
            "Content-Length": str(len(chunk)),
            "Content-Type": mime_type,
            "Cache-Control": "public, max-age=86400",
        }
        return Response(content=chunk, status_code=206, headers=headers)

    # 2. Fallback to Cloudflare R2
    if not chapter.audio_url:
        raise NotFoundError("Chapter audio not found or not synthesized yet")

    presigned = presign_r2_url_or_key(chapter.audio_url)
    if not presigned:
        raise NotFoundError("Could not resolve authenticated chapter audio stream")

    return RedirectResponse(url=presigned, status_code=307)


@router.get(
    "/{project_id}/segments/{segment_id}/audio-content",
)
async def get_segment_audio_content(
    project_id: str,
    segment_id: str,
    db: AsyncSession = Depends(get_db),
):
    """Redirect to authenticated presigned audio take for segment."""
    from app.models.chapter import ScriptSegmentModel

    seg_exists = (
        await db.execute(
            select(ScriptSegmentModel.id)
            .join(ChapterModel, ScriptSegmentModel.chapter_id == ChapterModel.id)
            .where(
                ScriptSegmentModel.id == segment_id,
                ChapterModel.project_id == project_id,
            )
        )
    ).scalar_one_or_none()
    if not seg_exists:
        raise NotFoundError(f"Audio take for segment '{segment_id}' not found")

    presigned = presign_r2_url_or_key(f"projects/{project_id}/audio/takes/{segment_id}.wav")
    if not presigned:
        raise NotFoundError(f"Audio take for segment '{segment_id}' not found")

    return RedirectResponse(url=presigned, status_code=302)


@router.post(
    "/{project_id}/chapters/{chapter_id}/preflight-audio",
    response_model=ApiResponse[ChapterPreflightAudioResponse],
)
async def preflight_chapter_audio(
    project_id: str,
    chapter_id: str,
    payload: ChapterPreflightAudioRequest = ChapterPreflightAudioRequest(),
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Inspect model dataset cache status and determine if user confirmation is required."""
    data = await ChapterService.preflight_audio(
        project_id=project_id,
        chapter_id=chapter_id,
        user_id=current_user.id,
        payload=payload,
        db=db,
    )
    return ApiResponse(
        data=data,
        message=data.message,
    )


@router.post(
    "/{project_id}/chapters/{chapter_id}/generate-audio",
    response_model=ApiResponse[ChapterGenerateAudioResponse],
)
async def generate_chapter_audio(
    project_id: str,
    chapter_id: str,
    payload: ChapterGenerateAudioSchema = ChapterGenerateAudioSchema(),
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Initiate audio synthesis for a chapter on Kaggle GPU worker with quota and pool verification."""
    data = await ChapterService.generate_chapter_audio(
        project_id=project_id,
        chapter_id=chapter_id,
        user_id=current_user.id,
        payload=payload,
        db=db,
    )
    return ApiResponse(
        data=data,
        message=data.message,
    )


@router.post(
    "/{project_id}/chapters/{chapter_id}/reset-audio",
    response_model=ApiResponse[ChapterDetailResponse],
)
async def reset_chapter_audio(
    project_id: str,
    chapter_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Reset chapter audio and clear generation status back to parsed."""
    data = await ChapterService.reset_chapter_audio(project_id, chapter_id, db)
    return ApiResponse(
        data=data,
        message="Chapter audio reset successfully",
    )


@router.post(
    "/{project_id}/chapters/{chapter_id}/verify-takes",
    response_model=ApiResponse[VerifyChapterTakesResponse],
)
async def verify_chapter_takes(
    project_id: str,
    chapter_id: str,
    payload: VerifyChapterTakesSchema = VerifyChapterTakesSchema(),
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Accept legacy unverified (or explicitly selected stale) takes as current without GPU regeneration."""
    data = await ChapterService.verify_chapter_takes(
        project_id=project_id,
        chapter_id=chapter_id,
        payload=payload,
        db=db,
    )
    return ApiResponse(
        data=data,
        message=data.message,
    )


@router.post(
    "/{project_id}/chapters/{chapter_id}/rebuild-master",
    response_model=ApiResponse[ChapterDetailResponse | dict],
)
async def rebuild_chapter_master(
    project_id: str,
    chapter_id: str,
    background: bool = Query(
        default=False, description="Rebuild master asynchronously in background"
    ),
    response: Response = None,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Rebuild the full playable chapter master WAV and alignment_json on CPU from active R2 segment takes."""
    if background:
        project = await ProjectService.get_project_by_id(project_id, db)
        job = await BackgroundJobService.enqueue(
            user_id=current_user.id,
            project_id=project_id,
            job_type="chapter_rebuild_master",
            title=f"Rebuilding chapter master: {project.title}",
            db=db,
            payload={"chapter_id": chapter_id},
            initial_step="Queued master WAV rebuild...",
        )
        if response:
            response.status_code = status.HTTP_202_ACCEPTED
        return ApiResponse(
            data=BackgroundJobService.serialize_background_job(job, project_title=project.title),
            message="Chapter master rebuild queued in background",
        )

    data = await ChapterService.rebuild_chapter_master_from_takes(
        project_id=project_id,
        chapter_id=chapter_id,
        db=db,
    )
    return ApiResponse(
        data=data,
        message="Chapter master rebuilt successfully from active takes.",
    )


@router.get("/{project_id}/chapters/{chapter_id}/quality-report")
async def get_chapter_quality_report(
    project_id: str,
    chapter_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Run automated Phase 6 quality control checks across a chapter's segments and takes."""
    from app.services.audio_qa import generate_chapter_quality_report

    report = await generate_chapter_quality_report(project_id, chapter_id, db)
    return ApiResponse(
        data=report.to_dict(),
        message="Chapter quality report generated successfully",
    )


@router.post("/{project_id}/chapters/{chapter_id}/qa/verify")
async def verify_chapter_audio_qa(
    project_id: str,
    chapter_id: str,
    payload: dict = Body(default_factory=dict),
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Align word-level ASR timestamps against chapter segments and score WER / spoken-tag leaks."""
    from app.services.chapter_qa_runner import ChapterQaRunnerService

    asr_words = payload.get("asr_words") or []
    report = await ChapterQaRunnerService.verify_chapter_from_asr(
        project_id=project_id,
        chapter_id=chapter_id,
        asr_words=asr_words,
        db=db,
    )
    return ApiResponse(
        data=report,
        message="Chapter audio QA verification completed",
    )


@router.post(
    "/{project_id}/generate-batch-audio",
    response_model=ApiResponse[GenerateBatchAudioResponse],
)
async def generate_batch_audio(
    project_id: str,
    payload: GenerateBatchAudioSchema = GenerateBatchAudioSchema(),
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Partition chapters across available Kaggle accounts into concurrent lanes and launch batch synthesis."""
    data = await ChapterService.generate_batch_audio(
        project_id=project_id,
        user=current_user,
        payload=payload,
        db=db,
    )
    return ApiResponse(
        data=data,
        message=data.message,
    )


@router.post(
    "/{project_id}/prepare-worker-job",
    response_model=ApiResponse[PrepareWorkerJobResponse],
)
async def prepare_external_worker_job(
    project_id: str,
    payload: PrepareWorkerJobSchema,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Prepare R2 manifest + self-contained worker script for an external GPU runner (e.g. Google Colab Pro)."""
    data = await ChapterService.prepare_external_worker_job(
        project_id=project_id,
        user=current_user,
        payload=payload,
        db=db,
    )
    return ApiResponse(
        data=data,
        message=data.message,
    )


@router.get(
    "/{project_id}/batch-audio-status",
    response_model=ApiResponse[BatchAudioStatusResponse],
)
async def get_batch_audio_status(
    project_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Poll multi-account lane progress and overall batch audio synthesis status."""
    data = await ChapterService.get_batch_audio_status(project_id=project_id, db=db)
    return ApiResponse(
        data=data,
        message="Batch audio status retrieved successfully",
    )


@router.post(
    "/{project_id}/cancel-batch-audio",
    response_model=ApiResponse[CancelBatchAudioResponse],
)
async def cancel_batch_audio(
    project_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Cancel in-flight batch synthesis lanes and release in-use Kaggle accounts."""
    data = await ChapterService.cancel_batch_audio(project_id=project_id, db=db)
    return ApiResponse(
        data=data,
        message=data.message,
    )


@router.post(
    "/{project_id}/chapters/{chapter_id}/send-telegram",
    response_model=ApiResponse[TelegramSendChapterResponse],
)
async def send_chapter_to_telegram(
    project_id: str,
    chapter_id: str,
    payload: TelegramSendChapterRequest = TelegramSendChapterRequest(),
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Deliver chapter audio directly to user's verified Telegram chat or channel."""
    data = await ChapterService.deliver_chapter_to_telegram(
        project_id=project_id,
        chapter_id=chapter_id,
        user=current_user,
        force_preview=payload.force_preview,
        db=db,
    )
    if not current_user.telegram_enabled:
        current_user.telegram_enabled = True
        await db.commit()

    return ApiResponse(
        data=data,
        message=data.message,
    )


@router.post(
    "/{project_id}/send-batch-telegram",
    response_model=ApiResponse[TelegramSendBatchResponse],
)
async def send_batch_chapters_to_telegram(
    project_id: str,
    payload: TelegramSendBatchRequest = TelegramSendBatchRequest(),
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Deliver a batch of chapters to Telegram in the background with 1.5s rate-limit pacing."""
    data = await ChapterService.deliver_batch_to_telegram(
        project_id=project_id,
        user=current_user,
        mode=payload.mode,
        chapter_ids=payload.chapter_ids,
        range_start=payload.range_start,
        range_end=payload.range_end,
        force_preview=payload.force_preview,
        db=db,
    )
    if not current_user.telegram_enabled:
        current_user.telegram_enabled = True
        await db.commit()

    return ApiResponse(
        data=data,
        message=data.message,
    )


@router.patch(
    "/{project_id}/segments/{segment_id}",
    response_model=ApiResponse[ScriptSegmentResponse],
)
async def update_segment(
    project_id: str,
    segment_id: str,
    payload: ScriptSegmentUpdateSchema,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Update a script segment (text, speaker, delivery_type, emotion, etc.)."""
    data = await ChapterService.update_segment(project_id, segment_id, payload, db)
    return ApiResponse(
        data=data,
        message="Segment updated successfully",
    )


@router.post(
    "/{project_id}/segments/batch-atmosphere",
    response_model=ApiResponse[list[ScriptSegmentResponse]],
)
async def batch_set_atmosphere(
    project_id: str,
    payload: BatchAtmosphereSchema,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Apply or clear atmosphere ambience across multiple script segments."""
    data = await ChapterService.batch_set_atmosphere(project_id, payload, db)
    return ApiResponse(
        data=data,
        message=f"Atmosphere updated for {len(data)} segment(s)",
    )


@router.post(
    "/{project_id}/segments/{segment_id}/regenerate-audio",
    response_model=ApiResponse[SegmentRegenerateAudioResponse],
)
async def regenerate_segment_audio(
    project_id: str,
    segment_id: str,
    payload: SegmentRegenerateAudioSchema = SegmentRegenerateAudioSchema(),
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Surgically synthesize an isolated audio take for a single script segment."""
    data = await ChapterService.regenerate_segment_audio(
        project_id, segment_id, payload, db, user_id=current_user.id
    )
    return ApiResponse(
        data=data,
        message=data.message,
    )


@router.get(
    "/{project_id}/segments/{segment_id}/takes",
    response_model=ApiResponse[SegmentTakeListResponse],
)
async def list_segment_takes(
    project_id: str,
    segment_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """List all immutable audio takes and generation provenance for a segment."""
    data = await ChapterService.list_segment_takes(project_id, segment_id, db)
    return ApiResponse(
        data=data,
        message="Segment takes retrieved successfully",
    )


@router.post(
    "/{project_id}/segments/{segment_id}/takes/{take_id}/activate",
    response_model=ApiResponse[SegmentTakeResponse],
)
async def activate_segment_take(
    project_id: str,
    segment_id: str,
    take_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Activate a prior immutable take as the segment's active audio."""
    data = await ChapterService.activate_segment_take(project_id, segment_id, take_id, db)
    return ApiResponse(
        data=data,
        message="Segment take activated successfully",
    )


@router.get("/{project_id}/segments/{segment_id}/audio-bytes")
async def get_segment_audio_bytes(
    project_id: str,
    segment_id: str,
    take_id: str | None = Query(default=None),
    raw: bool = Query(
        default=False,
        description="If true, return untouched original R2 audio without non-destructive edits",
    ),
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Stream WAV bytes for a segment take for CORS-safe browser Web Audio decoding in Studio."""
    from fastapi.responses import Response

    audio_bytes, media_type = await ChapterService.get_segment_audio_bytes(
        project_id=project_id,
        segment_id=segment_id,
        db=db,
        take_id=take_id,
        raw=raw,
    )
    return Response(
        content=audio_bytes,
        media_type=media_type,
        headers={"Cache-Control": "no-store"},
    )


@router.get(
    "/{project_id}/segments/{segment_id}/takes/{take_id}/edits",
    response_model=ApiResponse[SegmentTakeEditHistoryResponse],
)
async def list_take_edit_revisions(
    project_id: str,
    segment_id: str,
    take_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """List non-destructive edit revision history for a segment take."""
    data = await ChapterService.list_take_edit_revisions(project_id, segment_id, take_id, db)
    return ApiResponse(data=data, message="Take edit history retrieved successfully")


@router.post(
    "/{project_id}/segments/{segment_id}/takes/{take_id}/edits",
    response_model=ApiResponse[SegmentTakeEditHistoryResponse],
)
async def create_take_edit_revision(
    project_id: str,
    segment_id: str,
    take_id: str,
    payload: SegmentTakeEditRevisionCreateSchema,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Save a new non-destructive edit revision (Cut / Insert Silence) for a segment take."""
    data = await ChapterService.create_take_edit_revision(
        project_id, segment_id, take_id, payload, db
    )
    return ApiResponse(data=data, message="Take edit revision saved successfully")


@router.post(
    "/{project_id}/segments/{segment_id}/takes/{take_id}/edits/{revision_id}/activate",
    response_model=ApiResponse[SegmentTakeEditHistoryResponse],
)
async def activate_take_edit_revision(
    project_id: str,
    segment_id: str,
    take_id: str,
    revision_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Activate a historical edit revision (supports Undo, Redo, and 1-click Restore)."""
    data = await ChapterService.activate_take_edit_revision(
        project_id, segment_id, take_id, revision_id, db
    )
    return ApiResponse(data=data, message="Take edit revision activated successfully")


@router.post(
    "/{project_id}/segments/{segment_id}/takes/{take_id}/edits/revert",
    response_model=ApiResponse[SegmentTakeEditHistoryResponse],
)
async def revert_take_edits(
    project_id: str,
    segment_id: str,
    take_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """1-click Revert to Original: deactivate all non-destructive edits for this take."""
    data = await ChapterService.revert_take_edits(project_id, segment_id, take_id, db)
    return ApiResponse(data=data, message="Reverted take to original audio")


@router.post(
    "/{project_id}/segments/{segment_id}/split",
    response_model=ApiResponse[list[ScriptSegmentResponse]],
)
async def split_segment(
    project_id: str,
    segment_id: str,
    payload: ScriptSegmentSplitSchema,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Split a segment into two segments at the given character index."""
    data = await ChapterService.split_segment(project_id, segment_id, payload, db)
    return ApiResponse(
        data=data,
        message="Segment split successfully",
    )


@router.post(
    "/{project_id}/segments/{segment_id}/merge",
    response_model=ApiResponse[ScriptSegmentResponse],
)
async def merge_segment(
    project_id: str,
    segment_id: str,
    payload: ScriptSegmentMergeSchema,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Merge a segment with its previous or next adjacent segment."""
    data = await ChapterService.merge_segment(project_id, segment_id, payload, db)
    return ApiResponse(
        data=data,
        message="Segments merged successfully",
    )


@router.post(
    "/{project_id}/segments/batch-merge",
    response_model=ApiResponse[ScriptSegmentResponse],
)
async def batch_merge_segments(
    project_id: str,
    payload: ScriptSegmentBatchMergeSchema,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Merge multiple contiguous segments into the first segment."""
    data = await ChapterService.batch_merge_segments(project_id, payload, db)
    return ApiResponse(
        data=data,
        message="Segments batch-merged successfully",
    )


@router.get(
    "/{project_id}/raw-content",
    response_model=ApiResponse[RawContentResponse],
)
async def get_raw_manuscript_content(
    project_id: str,
    offset: int = Query(default=0, ge=0, description="Character offset in manuscript"),
    limit: int = Query(default=150000, ge=10, le=500000, description="Chunk size in characters"),
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Stream/chunk raw unparsed manuscript content for fast, responsive infinite scrolling."""
    data = await ProjectService.get_raw_manuscript_chunk(
        project_id=project_id,
        offset=offset,
        limit=limit,
        db=db,
    )
    return ApiResponse(
        data=data,
        message="Raw manuscript content retrieved successfully",
    )


@router.post(
    "/{project_id}/import-url",
    response_model=ApiResponse[UrlImportResponse],
)
async def import_project_url(
    project_id: str,
    payload: UrlImportRequest,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Fetch text from a web URL for importing into project chapters."""
    text, title = await ProjectService.import_text_from_url(payload.url)
    return ApiResponse(
        data=UrlImportResponse(url=payload.url, title=title, text=text),
        message="Text imported from URL successfully",
    )


@router.get(
    "/{project_id}/package-preview",
    response_model=ApiResponse[PackagePreviewResponse],
)
async def get_project_package_preview(
    project_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Retrieve metadata and chapter status for packaging and download."""
    data = await AudioPackagingService.get_package_preview(project_id, db)
    return ApiResponse(
        data=PackagePreviewResponse(**data),
        message="Package preview retrieved successfully",
    )


@router.get(
    "/{project_id}/chapters/{chapter_id}/package-mp3",
)
async def download_packaged_chapter_mp3(
    project_id: str,
    chapter_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Download a single chapter packaged as a standalone MP3 file with embedded
    ID3 tags and project cover art.
    """
    mp3_bytes, filename, _duration = await AudioPackagingService.package_single_chapter_mp3(
        project_id=project_id,
        chapter_id=chapter_id,
        db=db,
    )
    return Response(
        content=mp3_bytes,
        media_type="audio/mpeg",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Access-Control-Expose-Headers": "Content-Disposition",
        },
    )


@router.post(
    "/{project_id}/package-download",
)
async def download_packaged_chapters_archive(
    project_id: str,
    payload: PackageChaptersRequest = PackageChaptersRequest(),
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Package multiple chapters into a single ZIP archive containing standardized MP3s.
    Files are structured as '{Project Name}/{Project Name} Chapter X.mp3' for seamless
    extraction to ~/Downloads/{Project Name}/*.mp3.
    """
    import shutil
    import tempfile
    from pathlib import Path

    from starlette.background import BackgroundTask

    tmp_dir = Path(tempfile.mkdtemp(prefix="novelova_pkg_download_"))
    try:
        (
            archive_path,
            archive_filename,
            _items,
        ) = await AudioPackagingService.package_chapters_archive_to_file(
            project_id=project_id,
            db=db,
            output_dir=tmp_dir,
            mode=payload.mode,
            chapter_ids=payload.chapter_ids,
            range_start=payload.range_start,
            range_end=payload.range_end,
        )
    except BaseException:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        raise

    return FileResponse(
        path=str(archive_path),
        media_type="application/zip",
        filename=archive_filename,
        headers={
            "Access-Control-Expose-Headers": "Content-Disposition",
        },
        background=BackgroundTask(shutil.rmtree, str(tmp_dir), True),
    )


@router.get(
    "/{project_id}/export-archive",
)
async def export_project_archive(
    project_id: str,
    background: bool = Query(default=False, description="Run full archive export in background"),
    response: Response = None,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Export full project archive as a standalone ZIP bundle.
    Contains all chapters, segments, tagging history, character profiles,
    pronunciations, and media files for seamless migration/backup.
    """
    if background:
        project = await ProjectService.get_project_by_id(project_id, db)
        job = await BackgroundJobService.enqueue(
            user_id=current_user.id,
            project_id=project_id,
            job_type="project_export_archive",
            title=f"Exporting full backup: {project.title}",
            db=db,
            initial_step="Queued full archive backup...",
        )
        if response:
            response.status_code = status.HTTP_202_ACCEPTED
        return ApiResponse(
            data=BackgroundJobService.serialize_background_job(job, project_title=project.title),
            message="Project archive export queued in background",
        )

    zip_buf, filename = await ProjectArchiveService.export_project(project_id, db)
    return StreamingResponse(
        zip_buf,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Access-Control-Expose-Headers": "Content-Disposition",
        },
    )


@router.post(
    "/preview-archive",
    response_model=ApiResponse[ProjectArchivePreviewResponse],
)
async def preview_project_archive(
    file: UploadFile = File(...),
    current_user: UserModel = Depends(get_current_user),
):
    """Inspect and preview metadata from an uploaded project archive ZIP before importing."""
    content = await file.read()
    preview = ProjectArchiveService.preview_project_archive(content)
    return ApiResponse(
        data=preview,
        message="Archive preview generated successfully",
    )


@router.post(
    "/import-archive",
    response_model=ApiResponse[ProjectResponse | dict],
    status_code=status.HTTP_201_CREATED,
)
async def import_project_archive(
    file: UploadFile = File(...),
    override_title: str | None = Form(default=None),
    background: bool = Query(default=False, description="Run project archive import in background"),
    response: Response = None,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Import an entire project ZIP archive under current user account.
    Restores chapters, segments, speaker attributions, character roster, rules, and history.
    """
    content = await file.read()
    if background:
        staged_path = BackgroundJobService.stage_upload_bytes(
            file.filename or "project-archive.zip", content
        )
        display_title = (override_title or "").strip() or (file.filename or "Project Archive")
        job = await BackgroundJobService.enqueue(
            user_id=current_user.id,
            project_id=None,
            job_type="project_import_archive",
            title=f"Importing archive: {display_title}",
            db=db,
            payload={
                "staged_zip_path": staged_path,
                "override_title": override_title,
            },
            initial_step="Archive uploaded, queued for import...",
        )
        if response:
            response.status_code = status.HTTP_202_ACCEPTED
        return ApiResponse(
            data=BackgroundJobService.serialize_background_job(job),
            message="Project archive import queued in background",
        )

    imported_project = await ProjectArchiveService.import_project_archive(
        zip_bytes=content,
        user_id=current_user.id,
        db=db,
        override_title=override_title,
    )
    return ApiResponse(
        data=ProjectService.project_to_response(imported_project),
        message=f"Project '{imported_project.title}' imported successfully",
    )


@router.post(
    "/{project_id}/packaging-jobs",
    response_model=ApiResponse[PackagingJobResponse],
    status_code=202,
)
async def create_packaging_job(
    project_id: str,
    payload: CreatePackagingJobRequest = CreatePackagingJobRequest(),
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Start an async, resumable multi-volume packaging job (MP3 ZIP or chaptered M4B)."""
    from app.services.packaging_jobs import PackagingJobService

    job = await PackagingJobService.create_and_start_job(
        project_id=project_id,
        user_id=current_user.id,
        payload=payload,
        db=db,
    )
    return ApiResponse(
        data=PackagingJobResponse.model_validate(job),
        message=f"Packaging job started ({job.total_volumes} volume(s), {job.format.upper()})",
    )


@router.get(
    "/{project_id}/packaging-jobs",
    response_model=ApiResponse[PackagingJobListResponse],
)
async def list_packaging_jobs(
    project_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """List recent async packaging jobs and volumes for a project."""
    from app.services.packaging_jobs import PackagingJobService

    jobs = await PackagingJobService.list_jobs(project_id, db)
    return ApiResponse(
        data=PackagingJobListResponse(
            jobs=[PackagingJobResponse.model_validate(j) for j in jobs],
            total=len(jobs),
        ),
        message="Packaging jobs retrieved successfully",
    )


@router.get(
    "/{project_id}/packaging-jobs/{job_id}",
    response_model=ApiResponse[PackagingJobResponse],
)
async def get_packaging_job(
    project_id: str,
    job_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Retrieve status and per-volume progress of an async packaging job."""
    from app.services.packaging_jobs import PackagingJobService

    job = await PackagingJobService.get_job(project_id, job_id, db)
    return ApiResponse(
        data=PackagingJobResponse.model_validate(job),
        message="Packaging job retrieved successfully",
    )


@router.post(
    "/{project_id}/packaging-jobs/{job_id}/resume",
    response_model=ApiResponse[PackagingJobResponse],
)
async def resume_packaging_job(
    project_id: str,
    job_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Resume a failed or interrupted packaging job without re-encoding completed volumes."""
    from app.services.packaging_jobs import PackagingJobService

    job = await PackagingJobService.resume_job(project_id, job_id, db)
    return ApiResponse(
        data=PackagingJobResponse.model_validate(job),
        message="Packaging job resumed",
    )


@router.delete(
    "/{project_id}/packaging-jobs/{job_id}",
    response_model=ApiResponse[dict],
)
async def delete_packaging_job(
    project_id: str,
    job_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Delete a packaging job and remove all generated volume artifacts."""
    from app.services.packaging_jobs import PackagingJobService

    await PackagingJobService.delete_job(project_id, job_id, db)
    return ApiResponse(
        data={"deleted": True, "id": job_id},
        message="Packaging job deleted successfully",
    )


@router.get(
    "/{project_id}/packaging-jobs/{job_id}/volumes/{volume_id}/download",
)
async def download_packaging_volume(
    project_id: str,
    job_id: str,
    volume_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Stream a completed packaged volume file directly from disk."""
    from app.services.packaging_jobs import PackagingJobService
    from fastapi.responses import FileResponse

    file_path, filename, media_type = await PackagingJobService.get_volume_download_info(
        project_id, job_id, volume_id, db
    )
    return FileResponse(
        path=str(file_path),
        media_type=media_type,
        filename=filename,
        headers={"Access-Control-Expose-Headers": "Content-Disposition"},
    )


@router.post(
    "/{project_id}/chapters/{chapter_id}/export-stems",
)
async def export_chapter_audacity_stems(
    project_id: str,
    chapter_id: str,
    payload: ExportStemsRequest = ExportStemsRequest(),
    background: bool = Query(
        default=False, description="Build stems ZIP asynchronously in background"
    ),
    response: Response = None,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Export a single synthesized chapter as a DAW-ready Audacity multi-track stems ZIP."""
    if background:
        project = await ProjectService.get_project_by_id(project_id, db)
        job = await BackgroundJobService.enqueue(
            user_id=current_user.id,
            project_id=project_id,
            job_type="chapter_export_stems",
            title=f"Exporting Audacity stems: {project.title}",
            db=db,
            payload={
                "chapter_id": chapter_id,
                "include_atmosphere": payload.include_atmosphere,
                "include_master": payload.include_master,
                "speaker_gains": payload.speaker_gains,
            },
            initial_step="Queued multi-track stems export...",
        )
        if response:
            response.status_code = status.HTTP_202_ACCEPTED
        return ApiResponse(
            data=BackgroundJobService.serialize_background_job(job, project_title=project.title),
            message="Audacity stems export queued in background",
        )

    from app.services.stems_export import AudacityStemsExportService
    from fastapi.responses import FileResponse
    from starlette.background import BackgroundTask

    (
        tmp_zip_path,
        zip_filename,
        _manifest,
    ) = await AudacityStemsExportService.export_chapter_stems_zip(
        project_id=project_id,
        chapter_id=chapter_id,
        db=db,
        include_atmosphere=payload.include_atmosphere,
        include_master=payload.include_master,
        speaker_gains=payload.speaker_gains,
    )
    return FileResponse(
        path=str(tmp_zip_path),
        media_type="application/zip",
        filename=zip_filename,
        headers={"Access-Control-Expose-Headers": "Content-Disposition"},
        background=BackgroundTask(lambda: tmp_zip_path.unlink(missing_ok=True)),
    )


@router.post(
    "/{project_id}/chapters/packaging/generate",
    response_model=ApiResponse[dict],
)
async def generate_chapter_packaging_metadata(
    project_id: str,
    payload: dict,
    background: bool = Query(default=False, description="Generate episode metadata asynchronously"),
    response: Response = None,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Generate structured episode titles, recaps, content warnings, and YouTube/podcast descriptions."""
    from app.schemas.chapter import ChapterPackagingGenerateRequest
    from app.services.chapter_packaging import ChapterPackagingService

    dto = ChapterPackagingGenerateRequest(**payload)
    if background:
        project = await ProjectService.get_project_by_id(project_id, db)
        job = await BackgroundJobService.enqueue(
            user_id=current_user.id,
            project_id=project_id,
            job_type="chapter_packaging_generate",
            title=f"Generating episode metadata: {project.title}",
            db=db,
            payload={
                "chapter_ids": dto.chapter_ids,
                "style": dto.style,
            },
            initial_step="Queued LLM episode metadata generation...",
        )
        if response:
            response.status_code = status.HTTP_202_ACCEPTED
        return ApiResponse(
            data=BackgroundJobService.serialize_background_job(job, project_title=project.title),
            message="Episode packaging metadata generation queued in background",
        )

    res = await ChapterPackagingService.generate_packaging(
        project_id=project_id,
        chapter_ids=dto.chapter_ids,
        style=dto.style,
        db=db,
    )
    return ApiResponse(
        data=res,
        message=res["message"],
    )
