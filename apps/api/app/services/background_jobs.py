"""Unified persisted asynchronous background job engine and global jobs feed.

Handles heavy operations (exports, imports, audio master rebuilds, stems export,
LLM batch tasks, character sync/merge, foley scan/apply, project & account deletion)
with automatic retry backoff, cancellation, disk artifact downloads, restart recovery,
and FCM push notifications.
"""

from __future__ import annotations

import asyncio
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
from app.db.session import API_ROOT, get_session_factory
from app.models.background_job import BackgroundJobModel
from app.models.continuity import ContinuityAuditRunModel
from app.models.packaging_job import PackagingJobModel
from app.models.parse_job import ParseJobModel
from app.models.project import ProjectModel
from app.models.sfx_cue_job import SfxCueJobModel
from app.models.sfx_design_job import SfxDesignJobModel
from app.models.tagging_job import TaggingJobModel
from app.models.user import UserModel
from app.models.voice_design_job import VoiceDesignJobModel
from app.services.fcm_notifications import FcmNotificationService
from novelova_core.exceptions import NotFoundError, ValidationError
from novelova_core.logging import setup_logger
from sqlalchemy import delete, desc, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

logger = setup_logger("novelova.background_jobs")

ACTIVE_BACKGROUND_TASKS: dict[str, asyncio.Task] = {}
JOB_ARTIFACTS_DIR = API_ROOT / "storage" / "job_artifacts"
JOB_STAGING_DIR = API_ROOT / "storage" / "job_staging"

TRANSIENT_EXCEPTIONS = (
    httpx.TimeoutException,
    httpx.ConnectError,
    httpx.RemoteProtocolError,
    TimeoutError,
    ConnectionError,
    OperationalError,
)


def utc_now() -> datetime:
    return datetime.now(UTC)


def _normalize_status(status: str | None) -> str:
    s = (status or "").lower().strip()
    if s in ("pending", "queued", "waiting"):
        return "queued"
    if s in ("running", "processing", "in_progress", "deleting"):
        return "running"
    if s in ("completed", "complete", "done", "succeeded", "success"):
        return "completed"
    if s in ("cancelled", "canceled"):
        return "cancelled"
    if s in ("failed", "error"):
        return "failed"
    return s or "queued"


class BackgroundJobService:
    @classmethod
    def get_artifact_dir(cls, job_id: str) -> Path:
        path = JOB_ARTIFACTS_DIR / job_id
        path.mkdir(parents=True, exist_ok=True)
        return path

    @classmethod
    def stage_upload_bytes(cls, filename: str, data: bytes) -> str:
        """Persist an uploaded file to disk so an async import job can process & retry it."""
        import uuid

        JOB_STAGING_DIR.mkdir(parents=True, exist_ok=True)
        safe_name = Path(filename or "upload.zip").name
        target = JOB_STAGING_DIR / f"{uuid.uuid4().hex}_{safe_name}"
        target.write_bytes(data)
        return str(target)

    @classmethod
    async def enqueue(
        cls,
        *,
        user_id: str,
        job_type: str,
        title: str,
        db: AsyncSession,
        project_id: str | None = None,
        payload: dict[str, Any] | None = None,
        max_retries: int = 2,
        initial_step: str = "Queued...",
    ) -> BackgroundJobModel:
        job = BackgroundJobModel(
            user_id=user_id,
            project_id=project_id,
            job_type=job_type,
            title=title,
            status="queued",
            progress_percent=0.0,
            current_step=initial_step,
            payload_json=payload or {},
            max_retries=max_retries,
        )
        db.add(job)
        await db.commit()
        await db.refresh(job)
        cls.schedule_task(job.id)
        return job

    @classmethod
    def schedule_task(cls, job_id: str) -> asyncio.Task:
        existing = ACTIVE_BACKGROUND_TASKS.get(job_id)
        if existing and not existing.done():
            return existing
        task = asyncio.create_task(cls._execute_job_worker(job_id))
        ACTIVE_BACKGROUND_TASKS[job_id] = task
        return task

    @classmethod
    async def update_progress(
        cls,
        job_id: str,
        *,
        progress_percent: float | None = None,
        current_step: str | None = None,
    ) -> None:
        factory = get_session_factory()
        async with factory() as db:
            job = await db.get(BackgroundJobModel, job_id)
            if not job or job.status in ("cancelled", "completed", "failed"):
                return
            if progress_percent is not None:
                job.progress_percent = max(0.0, min(100.0, round(progress_percent, 1)))
            if current_step is not None:
                job.current_step = current_step[:500]
            job.updated_at = utc_now()
            await db.commit()

    @classmethod
    async def _execute_job_worker(cls, job_id: str) -> None:
        factory = get_session_factory()
        try:
            while True:
                async with factory() as db:
                    job = await db.get(BackgroundJobModel, job_id)
                    if not job:
                        return
                    if job.status == "cancelled":
                        return
                    job.status = "running"
                    if not job.started_at:
                        job.started_at = utc_now()
                    job.error_message = None
                    if job.progress_percent < 5.0:
                        job.progress_percent = 5.0
                    job.updated_at = utc_now()
                    await db.commit()

                    job_type = job.job_type
                    user_id = job.user_id
                    project_id = job.project_id
                    title = job.title
                    payload = dict(job.payload_json or {})
                    retry_count = job.retry_count
                    max_retries = job.max_retries

                try:
                    outcome = await cls._dispatch_handler(
                        job_id=job_id,
                        job_type=job_type,
                        user_id=user_id,
                        project_id=project_id,
                        payload=payload,
                    )

                    async with factory() as db:
                        job = await db.get(BackgroundJobModel, job_id)
                        if not job:
                            return
                        if job.status == "cancelled":
                            return
                        job.status = "completed"
                        job.progress_percent = 100.0
                        job.current_step = outcome.get("message") or "Completed"
                        job.result_json = outcome.get("result") or {}
                        if outcome.get("project_id"):
                            job.project_id = outcome["project_id"]
                        if outcome.get("artifact_path"):
                            job.artifact_path = str(outcome["artifact_path"])
                            job.artifact_filename = outcome.get("artifact_filename")
                            job.artifact_media_type = (
                                outcome.get("artifact_media_type") or "application/octet-stream"
                            )
                        job.completed_at = utc_now()
                        job.updated_at = utc_now()
                        final_project_id = job.project_id
                        await db.commit()

                    FcmNotificationService.notify_job_event_background(
                        user_id=user_id,
                        title=f"Completed: {title}",
                        body=outcome.get("message") or "Your background job is ready.",
                        job_id=job_id,
                        job_type=job_type,
                        status="completed",
                        project_id=final_project_id,
                    )
                    logger.info("Background job %s (%s) completed", job_id, job_type)
                    return

                except asyncio.CancelledError:
                    logger.info("Background job %s (%s) cancelled", job_id, job_type)
                    return

                except TRANSIENT_EXCEPTIONS as exc:
                    if retry_count < max_retries:
                        next_retry = retry_count + 1
                        backoff = min(2**next_retry, 15)
                        logger.warning(
                            "Transient error in job %s (%s); retry %d/%d in %ds: %s",
                            job_id,
                            job_type,
                            next_retry,
                            max_retries,
                            backoff,
                            exc,
                        )
                        async with factory() as db:
                            job = await db.get(BackgroundJobModel, job_id)
                            if job and job.status != "cancelled":
                                job.retry_count = next_retry
                                job.current_step = (
                                    f"Temporary error, retrying ({next_retry}/{max_retries})..."
                                )
                                job.updated_at = utc_now()
                                await db.commit()
                        await asyncio.sleep(backoff)
                        continue
                    # Exhausted retries -> fall through to mark failed
                    await cls._mark_failed(
                        job_id=job_id,
                        user_id=user_id,
                        project_id=project_id,
                        job_type=job_type,
                        title=title,
                        error=str(exc),
                    )
                    return

                except Exception as exc:
                    logger.error(
                        "Background job %s (%s) failed: %s",
                        job_id,
                        job_type,
                        exc,
                        exc_info=True,
                    )
                    await cls._mark_failed(
                        job_id=job_id,
                        user_id=user_id,
                        project_id=project_id,
                        job_type=job_type,
                        title=title,
                        error=str(exc),
                    )
                    return
        finally:
            ACTIVE_BACKGROUND_TASKS.pop(job_id, None)

    @classmethod
    async def _mark_failed(
        cls,
        *,
        job_id: str,
        user_id: str,
        project_id: str | None,
        job_type: str,
        title: str,
        error: str,
    ) -> None:
        factory = get_session_factory()
        async with factory() as db:
            job = await db.get(BackgroundJobModel, job_id)
            if job:
                job.status = "failed"
                job.error_message = error[:2000]
                job.current_step = "Failed"
                job.completed_at = utc_now()
                job.updated_at = utc_now()
                await db.commit()

        FcmNotificationService.notify_job_event_background(
            user_id=user_id,
            title=f"Failed: {title}",
            body=error[:160] or "Background job failed. Click to retry.",
            job_id=job_id,
            job_type=job_type,
            status="failed",
            project_id=project_id,
        )

    @classmethod
    async def _dispatch_handler(
        cls,
        *,
        job_id: str,
        job_type: str,
        user_id: str,
        project_id: str | None,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        factory = get_session_factory()

        if job_type == "project_delete":
            from app.services.project import ProjectService

            target_id = str(payload.get("project_id") or project_id or "")
            if not target_id:
                raise ValidationError("Missing project_id for deletion job")

            async def _on_delete_progress(purged: int, total: int, step: str) -> None:
                pct = 10.0 + (85.0 * purged / total) if total > 0 else 50.0
                await cls.update_progress(job_id, progress_percent=pct, current_step=step)

            purged_chapters = await ProjectService._execute_delete_project_worker(
                target_id,
                progress_callback=_on_delete_progress,
            )
            return {
                "message": f"Deleted project ({purged_chapters} chapters purged)",
                "result": {
                    "deleted": True,
                    "project_id": target_id,
                    "purged_chapters": purged_chapters,
                },
            }

        if job_type == "account_delete":
            from app.services.project import ProjectService

            await cls.update_progress(
                job_id, progress_percent=10.0, current_step="Finding user projects to purge..."
            )
            async with factory() as db:
                project_ids = list(
                    (
                        await db.execute(
                            select(ProjectModel.id).where(ProjectModel.user_id == user_id)
                        )
                    )
                    .scalars()
                    .all()
                )

            total_projects = len(project_ids)
            for idx, pid in enumerate(project_ids, start=1):
                await cls.update_progress(
                    job_id,
                    progress_percent=10.0 + (80.0 * (idx - 1) / max(1, total_projects)),
                    current_step=f"Purging project {idx} of {total_projects}...",
                )
                await ProjectService._execute_delete_project_worker(pid)

            await cls.update_progress(
                job_id, progress_percent=95.0, current_step="Removing user account..."
            )
            async with factory() as db:
                await db.execute(delete(UserModel).where(UserModel.id == user_id))
                await db.commit()
            return {
                "message": f"Account deleted ({total_projects} project(s) purged)",
                "result": {"deleted": True, "user_id": user_id, "purged_projects": total_projects},
            }

        if job_type == "project_export_raw":
            from app.services.project import ProjectService

            if not project_id:
                raise ValidationError("project_id is required")
            await cls.update_progress(
                job_id, progress_percent=20.0, current_step="Building LLM context ZIP archive..."
            )
            async with factory() as db:
                zip_buf, archive_name = await ProjectService.export_project_archive(project_id, db)

            out_path = cls.get_artifact_dir(job_id) / archive_name
            out_path.write_bytes(zip_buf.getvalue())
            return {
                "message": f"Export ready: {archive_name}",
                "artifact_path": str(out_path),
                "artifact_filename": archive_name,
                "artifact_media_type": "application/zip",
                "result": {
                    "download_url": f"/jobs/{job_id}/download",
                    "filename": archive_name,
                    "size_bytes": out_path.stat().st_size,
                },
            }

        if job_type == "project_export_archive":
            from app.services.project_archive import ProjectArchiveService

            if not project_id:
                raise ValidationError("project_id is required")
            await cls.update_progress(
                job_id,
                progress_percent=20.0,
                current_step="Bundling chapters, characters, voices, and media...",
            )
            async with factory() as db:
                zip_buf, archive_name = await ProjectArchiveService.export_project(project_id, db)

            out_path = cls.get_artifact_dir(job_id) / archive_name
            out_path.write_bytes(zip_buf.getvalue())
            return {
                "message": f"Project backup ready: {archive_name}",
                "artifact_path": str(out_path),
                "artifact_filename": archive_name,
                "artifact_media_type": "application/zip",
                "result": {
                    "download_url": f"/jobs/{job_id}/download",
                    "filename": archive_name,
                    "size_bytes": out_path.stat().st_size,
                },
            }

        if job_type == "project_import_archive":
            from app.services.project_archive import ProjectArchiveService

            staged_path_str = payload.get("staged_zip_path")
            if not staged_path_str:
                raise ValidationError("Missing staged archive path")
            staged_path = Path(staged_path_str)
            if not staged_path.exists():
                raise NotFoundError(
                    "Uploaded archive file is no longer available. Please re-upload."
                )

            await cls.update_progress(
                job_id,
                progress_percent=25.0,
                current_step="Extracting and restoring project archive...",
            )
            zip_bytes = staged_path.read_bytes()
            async with factory() as db:
                imported = await ProjectArchiveService.import_project_archive(
                    zip_bytes=zip_bytes,
                    user_id=user_id,
                    db=db,
                    override_title=payload.get("override_title"),
                )
                await db.commit()
                imported_id = imported.id
                imported_title = imported.title

            # Clean up staged upload after success
            staged_path.unlink(missing_ok=True)
            return {
                "project_id": imported_id,
                "message": f"Imported project '{imported_title}'",
                "result": {"project_id": imported_id, "title": imported_title},
            }

        if job_type == "tagged_dataset_export":
            import time

            from app.services.tagged_dataset_exporter import TaggedDatasetExporterService

            project_ids = payload.get("project_ids") or None
            export_format = payload.get("format") or "json"
            artifact_dir = cls.get_artifact_dir(job_id)

            async def _on_export_progress(pct: float, step: str) -> None:
                await cls.update_progress(job_id, progress_percent=pct, current_step=step)

            last_cancel_check = 0.0
            cached_cancelled = False

            async def _is_export_cancelled() -> bool:
                nonlocal last_cancel_check, cached_cancelled
                if cached_cancelled:
                    return True
                now = time.monotonic()
                if (now - last_cancel_check) < 2.0:
                    return False
                last_cancel_check = now
                async with factory() as check_db:
                    row_status = (
                        await check_db.execute(
                            select(BackgroundJobModel.status).where(
                                BackgroundJobModel.id == job_id
                            )
                        )
                    ).scalar_one_or_none()
                    if row_status == "cancelled":
                        cached_cancelled = True
                        return True
                return False

            export_result = await TaggedDatasetExporterService.export_tagged_dataset_to_file(
                output_dir=artifact_dir,
                project_ids=project_ids,
                export_format=export_format,
                user_id=None,
                session_factory=factory,
                progress_callback=_on_export_progress,
                is_cancelled=_is_export_cancelled,
            )

            return {
                "message": (
                    f"Dataset ready: {export_result.archive_name} "
                    f"({export_result.total_chapters:,} chs, {export_result.total_segments:,} lines)"
                ),
                "artifact_path": str(export_result.archive_path),
                "artifact_filename": export_result.archive_name,
                "artifact_media_type": "application/zip",
                "result": {
                    "download_url": f"/jobs/{job_id}/download",
                    "filename": export_result.archive_name,
                    "size_bytes": export_result.size_bytes,
                    "total_projects": export_result.total_projects,
                    "total_chapters": export_result.total_chapters,
                    "total_segments": export_result.total_segments,
                    "total_dialogues": export_result.total_dialogues,
                },
            }

        if job_type == "chapter_rebuild_master":
            from app.services.chapter import ChapterService

            chapter_id = str(payload.get("chapter_id") or "")
            if not project_id or not chapter_id:
                raise ValidationError("project_id and chapter_id are required")
            await cls.update_progress(
                job_id,
                progress_percent=25.0,
                current_step="Downloading segment takes and rebuilding chapter master WAV...",
            )
            async with factory() as db:
                detail = await ChapterService.rebuild_chapter_master_from_takes(
                    project_id=project_id,
                    chapter_id=chapter_id,
                    db=db,
                )
                await db.commit()
            return {
                "message": f"Rebuilt master for '{detail.title}'",
                "result": {"chapter_id": chapter_id, "title": detail.title},
            }

        if job_type == "chapter_export_stems":
            from app.services.stems_export import AudacityStemsExportService

            chapter_id = str(payload.get("chapter_id") or "")
            if not project_id or not chapter_id:
                raise ValidationError("project_id and chapter_id are required")
            await cls.update_progress(
                job_id,
                progress_percent=25.0,
                current_step="Mixing per-speaker audio stems and building ZIP...",
            )
            async with factory() as db:
                (
                    tmp_zip_path,
                    zip_filename,
                    _manifest,
                ) = await AudacityStemsExportService.export_chapter_stems_zip(
                    project_id=project_id,
                    chapter_id=chapter_id,
                    db=db,
                    include_atmosphere=bool(payload.get("include_atmosphere", True)),
                    include_master=bool(payload.get("include_master", True)),
                    speaker_gains=payload.get("speaker_gains"),
                )

            out_path = cls.get_artifact_dir(job_id) / zip_filename
            shutil.move(str(tmp_zip_path), str(out_path))
            return {
                "message": f"Stems ready: {zip_filename}",
                "artifact_path": str(out_path),
                "artifact_filename": zip_filename,
                "artifact_media_type": "application/zip",
                "result": {
                    "download_url": f"/jobs/{job_id}/download",
                    "filename": zip_filename,
                    "size_bytes": out_path.stat().st_size,
                },
            }

        if job_type == "chapter_packaging_generate":
            from app.services.chapter_packaging import ChapterPackagingService

            if not project_id:
                raise ValidationError("project_id is required")
            await cls.update_progress(
                job_id,
                progress_percent=20.0,
                current_step="Generating episode titles, recaps, and descriptions...",
            )
            async with factory() as db:
                res = await ChapterPackagingService.generate_packaging(
                    project_id=project_id,
                    chapter_ids=payload.get("chapter_ids"),
                    style=payload.get("style") or "audiobook",
                    db=db,
                )
                await db.commit()
            return {
                "message": res.get("message") or "Episode packaging metadata generated",
                "result": res,
            }

        if job_type == "pronunciation_extract":
            from app.services.pronunciation_extractor import PronunciationExtractorService

            if not project_id:
                raise ValidationError("project_id is required")
            await cls.update_progress(
                job_id,
                progress_percent=20.0,
                current_step="Extracting pronunciation suggestions via LLM...",
            )
            async with factory() as db:
                res = await PronunciationExtractorService.extract_glossary(
                    project_id=project_id,
                    db=db,
                    chapter_ids=payload.get("chapter_ids"),
                    sample_chapters=int(payload.get("sample_chapters", 5)),
                    save_as_drafts=bool(payload.get("save_as_drafts", True)),
                )
                await db.commit()
            return {
                "message": res.get("message") or "Pronunciation glossary extracted",
                "result": res,
            }

        if job_type == "characters_sync":
            from app.services.character import CharacterService

            if not project_id:
                raise ValidationError("project_id is required")
            await cls.update_progress(
                job_id,
                progress_percent=25.0,
                current_step="Scanning dialogue segments and aggregating characters...",
            )
            async with factory() as db:
                chars = await CharacterService.sync_characters_from_segments(project_id, db)
                await db.commit()
                count = len(chars)
            return {
                "message": f"Synced {count} character(s)",
                "result": {"synced_count": count},
            }

        if job_type == "characters_merge":
            from app.schemas.character import CharacterMergeSchema
            from app.services.character import CharacterService

            if not project_id:
                raise ValidationError("project_id is required")
            dto = CharacterMergeSchema(**payload)
            await cls.update_progress(
                job_id,
                progress_percent=30.0,
                current_step="Merging character segments and updating stats...",
            )
            async with factory() as db:
                char = await CharacterService.merge_characters(project_id, dto, db)
                await db.commit()
                char_id, char_name = char.id, char.name
            return {
                "message": f"Merged character into '{char_name}'",
                "result": {"character_id": char_id, "name": char_name},
            }

        if job_type == "foley_scan":
            from app.services.sfx import SFXService

            sfx_id = str(payload.get("sfx_id") or "")
            if not project_id or not sfx_id:
                raise ValidationError("project_id and sfx_id are required")
            await cls.update_progress(
                job_id,
                progress_percent=25.0,
                current_step="Scanning novel segments for trigger matches...",
            )
            async with factory() as db:
                res = await SFXService.scan_foley_occurrences(
                    sfx_id=sfx_id,
                    project_id=project_id,
                    user_id=user_id,
                    triggers=payload.get("triggers"),
                    chapter_ids=payload.get("chapter_ids"),
                    db=db,
                )
            return {
                "message": f"Found {res.total_matches} trigger match(es)",
                "result": res.model_dump(),
            }

        if job_type == "foley_apply":
            from app.services.sfx import SFXService

            sfx_id = str(payload.get("sfx_id") or "")
            if not project_id or not sfx_id:
                raise ValidationError("project_id and sfx_id are required")
            await cls.update_progress(
                job_id,
                progress_percent=25.0,
                current_step="Applying Foley sound effect across matching segments...",
            )
            async with factory() as db:
                res = await SFXService.apply_foley_to_novel(
                    sfx_id=sfx_id,
                    project_id=project_id,
                    user_id=user_id,
                    action=payload.get("action") or "apply",
                    targets=payload.get("targets"),
                    triggers=payload.get("triggers"),
                    volume=payload.get("volume"),
                    db=db,
                )
                await db.commit()
            return {
                "message": res.message,
                "result": res.model_dump(),
            }

        raise ValidationError(f"Unsupported background job type: '{job_type}'")

    @classmethod
    async def retry_job(
        cls,
        job_id: str,
        user: UserModel,
        db: AsyncSession,
    ) -> BackgroundJobModel:
        job = await db.get(BackgroundJobModel, job_id)
        if not job or (user.role != "admin" and job.user_id != user.id):
            raise NotFoundError(f"Job '{job_id}' not found")
        if job.status in ("queued", "running"):
            return job
        job.status = "queued"
        job.progress_percent = 0.0
        job.current_step = "Re-queued for retry..."
        job.error_message = None
        job.completed_at = None
        job.retry_count = 0
        job.updated_at = utc_now()
        await db.commit()
        await db.refresh(job)
        cls.schedule_task(job.id)
        return job

    @classmethod
    async def cancel_job(
        cls,
        job_id: str,
        user: UserModel,
        db: AsyncSession,
        *,
        source: str | None = None,
    ) -> dict[str, Any]:
        """Cancel an active job from BackgroundJobModel or any specialized job table."""
        is_admin = user.role == "admin"

        # 1. BackgroundJobModel (default or source == "background")
        if source in (None, "", "background"):
            job = await db.get(BackgroundJobModel, job_id)
            if job and (is_admin or job.user_id == user.id):
                if job.status not in ("completed", "failed", "cancelled"):
                    task = ACTIVE_BACKGROUND_TASKS.get(job_id)
                    if task and not task.done():
                        task.cancel()
                    job.status = "cancelled"
                    job.current_step = "Cancelled by user"
                    job.completed_at = utc_now()
                    job.updated_at = utc_now()
                    await db.commit()
                    await db.refresh(job)
                return cls.serialize_background_job(job)

        # 2. Specialized job tables (parse, tagging, packaging, continuity, voice_design, sfx_design, sfx_cue)
        specialized_map: list[tuple[str, Any]] = [
            ("voice_design", VoiceDesignJobModel),
            ("sfx_design", SfxDesignJobModel),
            ("sfx_cue", SfxCueJobModel),
            ("parse", ParseJobModel),
            ("tagging", TaggingJobModel),
            ("packaging", PackagingJobModel),
            ("continuity", ContinuityAuditRunModel),
        ]
        if source and source != "background":
            specialized_map = [pair for pair in specialized_map if pair[0] == source]

        for src_name, model in specialized_map:
            row = await db.get(model, job_id)
            if not row:
                continue
            # Ownership check via user_id or project ownership
            if not is_admin:
                row_user_id = getattr(row, "user_id", None)
                if row_user_id and row_user_id != user.id:
                    continue
                if not row_user_id and getattr(row, "project_id", None):
                    proj = await db.get(ProjectModel, row.project_id)
                    if proj and proj.user_id != user.id:
                        continue

            if _normalize_status(row.status) not in ("completed", "failed", "cancelled"):
                row.status = "cancelled"
                if hasattr(row, "current_step"):
                    row.current_step = "Cancelled by user"
                if hasattr(row, "stage"):
                    row.stage = "cancelled"
                if hasattr(row, "stage_label"):
                    row.stage_label = "Cancelled by user"
                if hasattr(row, "completed_at"):
                    row.completed_at = utc_now()
                if hasattr(row, "updated_at"):
                    row.updated_at = utc_now()

                # Cancel in-process parse/format task if applicable
                if src_name == "parse" and getattr(row, "project_id", None):
                    try:
                        from app.services.parse_job import ACTIVE_PARSE_TASKS

                        key = (
                            f"{row.project_id}_format"
                            if getattr(row, "job_type", "") == "format"
                            else row.project_id
                        )
                        t = ACTIVE_PARSE_TASKS.get(key)
                        if t and not t.done():
                            t.cancel()
                    except Exception:
                        pass

                await db.commit()
            return {
                "id": row.id,
                "source": src_name,
                "status": "cancelled",
            }

        raise NotFoundError(f"Job '{job_id}' not found")

    @classmethod
    async def delete_job(
        cls,
        job_id: str,
        user: UserModel,
        db: AsyncSession,
    ) -> None:
        job = await db.get(BackgroundJobModel, job_id)
        if not job or (user.role != "admin" and job.user_id != user.id):
            raise NotFoundError(f"Job '{job_id}' not found")
        if job.status in ("queued", "running"):
            raise ValidationError("Cancel the active job before dismissing it")
        cls._cleanup_job_artifact(job.id, job.artifact_path)
        await db.execute(delete(BackgroundJobModel).where(BackgroundJobModel.id == job.id))
        await db.commit()

    @classmethod
    async def clear_finished_jobs(cls, user: UserModel, db: AsyncSession) -> int:
        stmt = select(BackgroundJobModel).where(
            BackgroundJobModel.status.in_(("completed", "failed", "cancelled"))
        )
        if user.role != "admin":
            stmt = stmt.where(BackgroundJobModel.user_id == user.id)
        rows = list((await db.execute(stmt)).scalars().all())
        for row in rows:
            cls._cleanup_job_artifact(row.id, row.artifact_path)
        if not rows:
            return 0
        ids = [r.id for r in rows]
        await db.execute(delete(BackgroundJobModel).where(BackgroundJobModel.id.in_(ids)))
        await db.commit()
        return len(ids)

    @classmethod
    def _cleanup_job_artifact(cls, job_id: str, artifact_path: str | None) -> None:
        try:
            if artifact_path:
                Path(artifact_path).unlink(missing_ok=True)
            art_dir = JOB_ARTIFACTS_DIR / job_id
            if art_dir.exists():
                shutil.rmtree(art_dir, ignore_errors=True)
        except Exception:
            pass

    @classmethod
    async def get_artifact_download_info(
        cls,
        job_id: str,
        user: UserModel,
        db: AsyncSession,
    ) -> tuple[Path, str, str]:
        job = await db.get(BackgroundJobModel, job_id)
        if not job or (user.role != "admin" and job.user_id != user.id):
            raise NotFoundError(f"Job '{job_id}' not found")
        if job.status != "completed" or not job.artifact_path:
            raise ValidationError("Download artifact is not available for this job")
        path = Path(job.artifact_path)
        if not path.exists():
            raise NotFoundError("Artifact file has expired or was removed. Please retry the job.")
        return (
            path,
            job.artifact_filename or path.name,
            job.artifact_media_type or "application/octet-stream",
        )

    @classmethod
    def serialize_background_job(
        cls, job: BackgroundJobModel, project_title: str | None = None
    ) -> dict[str, Any]:
        status = _normalize_status(job.status)
        has_download = bool(
            status == "completed" and job.artifact_path and Path(job.artifact_path).exists()
        )
        return {
            "id": job.id,
            "source": "background",
            "job_type": job.job_type,
            "title": job.title,
            "status": status,
            "progress_percent": float(job.progress_percent or 0.0),
            "current_step": job.current_step,
            "project_id": job.project_id,
            "project_title": project_title,
            "error_message": job.error_message,
            "download_url": f"/jobs/{job.id}/download" if has_download else None,
            "artifact_filename": job.artifact_filename if has_download else None,
            "can_retry": status in ("failed", "cancelled"),
            "can_cancel": status in ("queued", "running"),
            "can_dismiss": status in ("completed", "failed", "cancelled"),
            "retry_count": job.retry_count,
            "max_retries": job.max_retries,
            "result": job.result_json,
            "created_at": job.created_at.isoformat() if job.created_at else None,
            "updated_at": job.updated_at.isoformat() if job.updated_at else None,
            "completed_at": job.completed_at.isoformat() if job.completed_at else None,
        }

    @classmethod
    async def list_unified_jobs(
        cls,
        *,
        user: UserModel,
        db: AsyncSession,
        limit: int = 40,
    ) -> dict[str, Any]:
        """Return a unified feed of all active and recent jobs across every subsystem."""
        is_admin = user.role == "admin"

        # Resolve user's accessible projects + titles map
        proj_stmt = select(ProjectModel.id, ProjectModel.title, ProjectModel.status)
        if not is_admin:
            proj_stmt = proj_stmt.where(ProjectModel.user_id == user.id)
        proj_rows = (await db.execute(proj_stmt)).all()
        project_titles: dict[str, str] = {r.id: r.title for r in proj_rows}
        project_ids = list(project_titles.keys())

        items: list[dict[str, Any]] = []

        # 1. Unified BackgroundJobModel rows
        bg_stmt = (
            select(BackgroundJobModel).order_by(desc(BackgroundJobModel.created_at)).limit(limit)
        )
        if not is_admin:
            bg_stmt = bg_stmt.where(BackgroundJobModel.user_id == user.id)
        bg_jobs = list((await db.execute(bg_stmt)).scalars().all())
        for j in bg_jobs:
            items.append(
                cls.serialize_background_job(
                    j, project_title=project_titles.get(j.project_id or "")
                )
            )

        # 2. Project-scoped specialized jobs (Parse/Format, Tagging, Packaging, Continuity, Voice/SFX)
        if project_ids:
            # Parse & Format jobs
            parse_rows = list(
                (
                    await db.execute(
                        select(ParseJobModel)
                        .where(ParseJobModel.project_id.in_(project_ids))
                        .order_by(desc(ParseJobModel.created_at))
                        .limit(15)
                    )
                )
                .scalars()
                .all()
            )
            for j in parse_rows:
                ptitle = project_titles.get(j.project_id)
                label = "Formatting script" if j.job_type == "format" else "Parsing manuscript"
                items.append(
                    {
                        "id": j.id,
                        "source": "parse",
                        "job_type": f"manuscript_{j.job_type}",
                        "title": f"{label}: {ptitle}" if ptitle else label,
                        "status": _normalize_status(j.status),
                        "progress_percent": float(j.progress_percent or 0.0),
                        "current_step": j.current_step,
                        "project_id": j.project_id,
                        "project_title": ptitle,
                        "error_message": j.error_message,
                        "download_url": None,
                        "artifact_filename": None,
                        "can_retry": False,
                        "can_cancel": _normalize_status(j.status) in ("queued", "running"),
                        "can_dismiss": False,
                        "retry_count": 0,
                        "max_retries": 0,
                        "result": {
                            "processed_chapters": j.processed_chapters,
                            "total_chapters": j.total_chapters,
                        },
                        "created_at": j.created_at.isoformat() if j.created_at else None,
                        "updated_at": j.updated_at.isoformat() if j.updated_at else None,
                        "completed_at": j.completed_at.isoformat() if j.completed_at else None,
                    }
                )

            # Tagging jobs
            tag_rows = list(
                (
                    await db.execute(
                        select(TaggingJobModel)
                        .where(TaggingJobModel.project_id.in_(project_ids))
                        .order_by(desc(TaggingJobModel.created_at))
                        .limit(10)
                    )
                )
                .scalars()
                .all()
            )
            for j in tag_rows:
                ptitle = project_titles.get(j.project_id)
                items.append(
                    {
                        "id": j.id,
                        "source": "tagging",
                        "job_type": "llm_tagging",
                        "title": f"Speaker tagging: {ptitle}" if ptitle else "Speaker tagging",
                        "status": _normalize_status(j.status),
                        "progress_percent": float(j.progress_percent or 0.0),
                        "current_step": j.current_step or j.current_chapter_title,
                        "project_id": j.project_id,
                        "project_title": ptitle,
                        "error_message": j.error_message,
                        "download_url": None,
                        "artifact_filename": None,
                        "can_retry": False,
                        "can_cancel": _normalize_status(j.status) in ("queued", "running"),
                        "can_dismiss": False,
                        "retry_count": 0,
                        "max_retries": 0,
                        "result": {
                            "processed_chapters": j.processed_chapters,
                            "total_chapters": j.total_chapters,
                        },
                        "created_at": j.created_at.isoformat() if j.created_at else None,
                        "updated_at": j.updated_at.isoformat() if j.updated_at else None,
                        "completed_at": j.completed_at.isoformat() if j.completed_at else None,
                    }
                )

            # Packaging jobs
            pkg_rows = list(
                (
                    await db.execute(
                        select(PackagingJobModel)
                        .where(PackagingJobModel.project_id.in_(project_ids))
                        .order_by(desc(PackagingJobModel.created_at))
                        .limit(10)
                    )
                )
                .scalars()
                .all()
            )
            for j in pkg_rows:
                ptitle = project_titles.get(j.project_id)
                norm = _normalize_status(j.status)
                pct = float(
                    getattr(j, "progress_percentage", 0) or (100.0 if norm == "completed" else 0.0)
                )
                completed_at = getattr(j, "completed_at", None)
                items.append(
                    {
                        "id": j.id,
                        "source": "packaging",
                        "job_type": f"audio_packaging_{j.format}",
                        "title": f"Packaging ({j.format.upper()}): {ptitle}"
                        if ptitle
                        else "Audio packaging",
                        "status": norm,
                        "progress_percent": round(pct, 1),
                        "current_step": getattr(j, "current_step", None),
                        "project_id": j.project_id,
                        "project_title": ptitle,
                        "error_message": getattr(j, "error_message", None),
                        "download_url": None,
                        "artifact_filename": None,
                        "can_retry": False,
                        "can_cancel": norm in ("queued", "running"),
                        "can_dismiss": False,
                        "retry_count": 0,
                        "max_retries": 0,
                        "result": {
                            "completed_volumes": j.completed_volumes,
                            "total_volumes": j.total_volumes,
                        },
                        "created_at": j.created_at.isoformat() if j.created_at else None,
                        "updated_at": j.updated_at.isoformat() if j.updated_at else None,
                        "completed_at": completed_at.isoformat() if completed_at else None,
                    }
                )

            # Continuity audits
            cont_rows = list(
                (
                    await db.execute(
                        select(ContinuityAuditRunModel)
                        .where(ContinuityAuditRunModel.project_id.in_(project_ids))
                        .order_by(desc(ContinuityAuditRunModel.created_at))
                        .limit(10)
                    )
                )
                .scalars()
                .all()
            )
            for j in cont_rows:
                ptitle = project_titles.get(j.project_id)
                items.append(
                    {
                        "id": j.id,
                        "source": "continuity",
                        "job_type": "continuity_audit",
                        "title": f"Continuity audit: {ptitle}" if ptitle else "Continuity audit",
                        "status": _normalize_status(j.status),
                        "progress_percent": float(getattr(j, "progress_percent", 0.0) or 0.0),
                        "current_step": getattr(j, "stage_label", None)
                        or getattr(j, "stage", None),
                        "project_id": j.project_id,
                        "project_title": ptitle,
                        "error_message": getattr(j, "error_message", None),
                        "download_url": None,
                        "artifact_filename": None,
                        "can_retry": False,
                        "can_cancel": _normalize_status(j.status) in ("queued", "running"),
                        "can_dismiss": False,
                        "retry_count": 0,
                        "max_retries": 0,
                        "result": {"issues_found": getattr(j, "issues_found", 0)},
                        "created_at": j.created_at.isoformat() if j.created_at else None,
                        "updated_at": j.updated_at.isoformat() if j.updated_at else None,
                        "completed_at": j.completed_at.isoformat() if j.completed_at else None,
                    }
                )

            # Voice design, SFX design, SFX cue jobs (only active or very recent)
            for model, source_name, label in (
                (VoiceDesignJobModel, "voice_design", "Voice design"),
                (SfxDesignJobModel, "sfx_design", "SFX design"),
                (SfxCueJobModel, "sfx_cue", "Auto SFX cueing"),
            ):
                rows = list(
                    (
                        await db.execute(
                            select(model)
                            .where(model.project_id.in_(project_ids))
                            .order_by(desc(model.created_at))
                            .limit(8)
                        )
                    )
                    .scalars()
                    .all()
                )
                for j in rows:
                    ptitle = project_titles.get(j.project_id)
                    norm = _normalize_status(j.status)
                    pct = float(
                        getattr(j, "progress_percentage", None)
                        or getattr(j, "progress_percent", None)
                        or (100.0 if norm == "completed" else 0.0)
                    )
                    items.append(
                        {
                            "id": j.id,
                            "source": source_name,
                            "job_type": source_name,
                            "title": f"{label}: {ptitle}" if ptitle else label,
                            "status": norm,
                            "progress_percent": pct,
                            "current_step": getattr(j, "current_step", None),
                            "project_id": j.project_id,
                            "project_title": ptitle,
                            "error_message": getattr(j, "error_message", None),
                            "download_url": None,
                            "artifact_filename": None,
                            "can_retry": False,
                            "can_cancel": norm in ("queued", "running"),
                            "can_dismiss": False,
                            "retry_count": 0,
                            "max_retries": 0,
                            "result": None,
                            "created_at": j.created_at.isoformat() if j.created_at else None,
                            "updated_at": (
                                j.updated_at.isoformat()
                                if getattr(j, "updated_at", None)
                                else (j.created_at.isoformat() if j.created_at else None)
                            ),
                            "completed_at": (
                                j.completed_at.isoformat()
                                if getattr(j, "completed_at", None)
                                else None
                            ),
                        }
                    )

        # Sort: active (running/queued) first, then newest created_at descending
        def _sort_key(item: dict[str, Any]) -> tuple[int, str]:
            is_active = 0 if item["status"] in ("running", "queued") else 1
            return (is_active, "")  # secondary sort handled via reverse below

        items.sort(key=lambda it: it.get("created_at") or "", reverse=True)
        items.sort(key=lambda it: 0 if it["status"] in ("running", "queued") else 1)
        items = items[:limit]

        active_count = sum(1 for it in items if it["status"] in ("running", "queued"))
        completed_count = sum(1 for it in items if it["status"] == "completed")
        failed_count = sum(1 for it in items if it["status"] == "failed")

        return {
            "items": items,
            "active_count": active_count,
            "completed_count": completed_count,
            "failed_count": failed_count,
            "has_active": active_count > 0,
        }
