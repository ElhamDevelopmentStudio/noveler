import asyncio
import json
from typing import Any

from app.api.deps import get_current_user
from app.db.session import get_db, get_session_factory
from app.models.background_job import BackgroundJobModel
from app.models.user import UserModel
from app.services.background_jobs import BackgroundJobService
from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import FileResponse, StreamingResponse
from novelova_core.exceptions import NotFoundError
from novelova_core.models import ApiResponse
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter()


@router.get("", response_model=ApiResponse[dict[str, Any]])
async def list_jobs(
    limit: int = Query(default=40, ge=1, le=100),
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Return unified active and recent background jobs for the current user."""
    data = await BackgroundJobService.list_unified_jobs(
        user=current_user,
        db=db,
        limit=limit,
    )
    return ApiResponse(data=data, message="Jobs retrieved successfully")


@router.get("/events")
async def stream_jobs_events(
    request: Request,
    limit: int = Query(default=40, ge=1, le=100),
    current_user: UserModel = Depends(get_current_user),
):
    """SSE stream pushing live unified job queue updates without holding DB sessions open."""
    factory = get_session_factory()
    user_snapshot = current_user

    async def event_generator():
        last_serialized: str | None = None
        max_ticks = 150  # ~5 min per connection; client reconnects automatically
        for _ in range(max_ticks):
            if await request.is_disconnected():
                break

            try:
                async with factory() as session:
                    snapshot = await BackgroundJobService.list_unified_jobs(
                        user=user_snapshot,
                        db=session,
                        limit=limit,
                    )
            except Exception:
                yield ": keepalive\n\n"
                await asyncio.sleep(5.0)
                continue

            serialized = json.dumps(snapshot, separators=(",", ":"), default=str)
            if serialized != last_serialized:
                last_serialized = serialized
                yield f"data: {serialized}\n\n"
            else:
                yield ": keepalive\n\n"

            await asyncio.sleep(2.0 if snapshot["has_active"] else 5.0)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/{job_id}", response_model=ApiResponse[dict[str, Any]])
async def get_job(
    job_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Get a single background job status and result metadata."""
    job = await db.get(BackgroundJobModel, job_id)
    if not job or (current_user.role != "admin" and job.user_id != current_user.id):
        raise NotFoundError(f"Job '{job_id}' not found")
    return ApiResponse(
        data=BackgroundJobService.serialize_background_job(job),
        message="Job retrieved successfully",
    )


@router.post("/{job_id}/retry", response_model=ApiResponse[dict[str, Any]])
async def retry_job(
    job_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Retry a failed or cancelled background job."""
    job = await BackgroundJobService.retry_job(job_id, current_user, db)
    return ApiResponse(
        data=BackgroundJobService.serialize_background_job(job),
        message="Job re-queued for retry",
    )


@router.post("/{job_id}/cancel", response_model=ApiResponse[dict[str, Any]])
async def cancel_job(
    job_id: str,
    source: str | None = Query(
        default=None,
        description="Optional job source (background, voice_design, sfx_design, sfx_cue, parse, tagging, packaging, continuity)",
    ),
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Cancel a queued or running job across any subsystem."""
    data = await BackgroundJobService.cancel_job(job_id, current_user, db, source=source)
    return ApiResponse(
        data=data,
        message="Job cancelled",
    )


@router.delete("/{job_id}", response_model=ApiResponse[dict[str, Any]])
async def dismiss_job(
    job_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Dismiss a finished background job and clean up its artifact."""
    await BackgroundJobService.delete_job(job_id, current_user, db)
    return ApiResponse(
        data={"dismissed": True, "id": job_id},
        message="Job dismissed",
    )


@router.post("/clear-finished", response_model=ApiResponse[dict[str, Any]])
async def clear_finished_jobs(
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Clear all completed, failed, and cancelled background jobs."""
    cleared = await BackgroundJobService.clear_finished_jobs(current_user, db)
    return ApiResponse(
        data={"cleared": cleared},
        message=f"Cleared {cleared} finished job(s)",
    )


@router.get("/{job_id}/download")
async def download_job_artifact(
    job_id: str,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Download the generated artifact file (e.g. ZIP export or stems bundle) for a completed job."""
    path, filename, media_type = await BackgroundJobService.get_artifact_download_info(
        job_id, current_user, db
    )
    return FileResponse(
        path=str(path),
        media_type=media_type,
        filename=filename,
        headers={"Access-Control-Expose-Headers": "Content-Disposition"},
    )
