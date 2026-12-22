import asyncio
from datetime import UTC, datetime

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger
from novelova_core.logging import setup_logger

logger = setup_logger("novelova.scheduler")

scheduler = AsyncIOScheduler(timezone=UTC)
_kaggle_sync_lock = asyncio.Lock()
_voice_creation_sync_lock = asyncio.Lock()


async def sample_heartbeat_job():
    """Background scheduled job executing periodically."""
    logger.info("[Scheduler] Heartbeat job executed at %s", datetime.now(UTC).isoformat())


async def sample_cleanup_job():
    """Scheduled job to clean up temporary resources and expired packaging artifacts."""
    logger.info(
        "[Scheduler] Periodic maintenance/cleanup executed at %s",
        datetime.now(UTC).isoformat(),
    )
    try:
        from app.services.packaging_jobs import PackagingJobService

        await PackagingJobService.sweep_expired_packaging_artifacts()
    except Exception as exc:
        logger.warning("[Scheduler] Packaging artifact sweep error: %s", exc)
    try:
        from app.services.attachment import AttachmentService

        await AttachmentService.sweep_expired_chunked_uploads()
    except Exception as exc:
        logger.warning("[Scheduler] Chunked upload sweep error: %s", exc)


async def sync_in_flight_kaggle_jobs():
    """Background scheduled job: polls R2 receipts for in-flight generating chapters.

    Runs under a single-flight lock with bounded batch size so non-active chapters
    in a multi-chapter Kaggle batch transition cleanly to complete/failed in the DB
    without blocking the event loop.
    """
    if _kaggle_sync_lock.locked():
        return

    async with _kaggle_sync_lock:
        try:
            from app.db.session import get_session_factory
            from app.models.chapter import ChapterModel
            from app.services.chapter import ChapterService
            from app.services.kaggle_worker import KaggleWorkerService
            from sqlalchemy import select
            from sqlalchemy.orm import selectinload

            factory = get_session_factory()
            async with factory() as db:
                # Fetch lightweight metadata for ALL in-flight generating chapters (up to 500)
                # without loading segments upfront, so high-capacity waves (e.g. 7 lanes x 30 ch = 210)
                # never starve higher-numbered Colab lanes behind queued Kaggle lanes.
                meta_stmt = (
                    select(
                        ChapterModel.id,
                        ChapterModel.project_id,
                        ChapterModel.chapter_number,
                        ChapterModel.audio_job_id,
                    )
                    .where(
                        ChapterModel.audio_job_status == "generating",
                        ChapterModel.audio_job_id.isnot(None),
                    )
                    .order_by(ChapterModel.chapter_number.asc())
                    .limit(500)
                )
                in_flight_rows = list((await db.execute(meta_stmt)).all())
                if not in_flight_rows:
                    return

                # Probe receipts concurrently across unique in-flight chapters; only load full ORM
                # chapter + segments when a receipt actually exists in R2 / memory.
                async def _probe(row):
                    ch_id, proj_id, ch_num, jid = row
                    try:
                        rec = await KaggleWorkerService.check_job_receipt(jid, ch_num)
                        return (ch_id, proj_id) if rec else None
                    except Exception:
                        return None

                sem = asyncio.Semaphore(24)

                async def _bounded_probe(row):
                    async with sem:
                        return await _probe(row)

                ready_pairs = [
                    res
                    for res in await asyncio.gather(*(_bounded_probe(r) for r in in_flight_rows))
                    if res is not None
                ]
                if not ready_pairs:
                    return

                ready_ids = [p[0] for p in ready_pairs]
                chapters_stmt = (
                    select(ChapterModel)
                    .where(ChapterModel.id.in_(ready_ids))
                    .options(selectinload(ChapterModel.segments))
                    .order_by(ChapterModel.chapter_number.asc())
                )
                chapters = list((await db.execute(chapters_stmt)).scalars().all())

                for chapter in chapters:
                    try:
                        await ChapterService._sync_in_flight_audio(
                            chapter, chapter.project_id, db, check_segments=False
                        )
                    except Exception as chapter_err:
                        logger.warning(
                            "[Scheduler] Failed syncing in-flight audio for chapter %s: %s",
                            chapter.id,
                            chapter_err,
                        )
        except Exception as err:
            logger.warning("[Scheduler] sync_in_flight_kaggle_jobs failed: %s", err)


async def sync_in_flight_voice_creation_jobs():
    """Background sweep: poll R2 receipts for in-flight Voice & SFX Studio jobs and auto-draft completions."""
    if _voice_creation_sync_lock.locked():
        return

    async with _voice_creation_sync_lock:
        try:
            from app.services.sfx_creation import StandaloneSfxCreationService
            from app.services.speech_to_text import SpeechToTextService
            from app.services.voice_creation import StandaloneVoiceCreationService

            await StandaloneVoiceCreationService.sweep_in_flight_jobs()
            await StandaloneSfxCreationService.sweep_in_flight_jobs()
            await SpeechToTextService.sweep_in_flight_jobs()
        except Exception as err:
            logger.warning("[Scheduler] sync_in_flight_voice_creation_jobs failed: %s", err)


def setup_scheduled_jobs():
    """Register initial scheduled jobs."""
    # Poll R2 receipts for in-flight Kaggle audio chapters every 15 seconds (single-flight)
    if not scheduler.get_job("kaggle_receipt_sync"):
        scheduler.add_job(
            sync_in_flight_kaggle_jobs,
            trigger=IntervalTrigger(seconds=15),
            id="kaggle_receipt_sync",
            name="In-Flight Kaggle Audio Receipt Sync",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )

    # Poll R2 receipts & auto-draft completed Voice Design Studio jobs every 20 seconds
    if not scheduler.get_job("voice_creation_auto_draft_sync"):
        scheduler.add_job(
            sync_in_flight_voice_creation_jobs,
            trigger=IntervalTrigger(seconds=20),
            id="voice_creation_auto_draft_sync",
            name="Voice Creation Studio Auto-Draft Sync",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )

    # Run heartbeat every 60 seconds
    if not scheduler.get_job("system_heartbeat"):
        scheduler.add_job(
            sample_heartbeat_job,
            trigger=IntervalTrigger(seconds=60),
            id="system_heartbeat",
            name="System Health & Keepalive Check",
            replace_existing=True,
        )

    # VPS Disk Space Guardrail: check every 60s and auto-halt all synthesis if >= 90% full
    if not scheduler.get_job("disk_space_guard"):
        from app.core.disk_guard import check_and_enforce_disk_guard

        scheduler.add_job(
            check_and_enforce_disk_guard,
            trigger=IntervalTrigger(seconds=60),
            id="disk_space_guard",
            name="VPS Disk Space Guardrail (>=90% Auto-Halt)",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )

    # Run maintenance every 10 minutes
    if not scheduler.get_job("periodic_maintenance"):
        scheduler.add_job(
            sample_cleanup_job,
            trigger=IntervalTrigger(minutes=10),
            id="periodic_maintenance",
            name="Periodic Cache & Maintenance Sweep",
            replace_existing=True,
        )


def start_scheduler():
    """Start the APScheduler background thread."""
    import asyncio

    from apscheduler.schedulers.base import STATE_STOPPED

    if scheduler.running:
        loop = getattr(scheduler, "_eventloop", None)
        if loop is not None and loop.is_closed():
            scheduler.state = STATE_STOPPED
        else:
            return

    try:
        scheduler._eventloop = asyncio.get_running_loop()
    except RuntimeError:
        pass
    setup_scheduled_jobs()
    scheduler.start()
    logger.info("APScheduler background scheduler started successfully")


def shutdown_scheduler():
    """Gracefully shutdown the scheduler."""
    from apscheduler.schedulers.base import STATE_STOPPED

    if scheduler.running:
        loop = getattr(scheduler, "_eventloop", None)
        if loop is not None and loop.is_closed():
            scheduler.state = STATE_STOPPED
            return
        try:
            scheduler.shutdown(wait=False)
            logger.info("APScheduler background scheduler shut down")
        except RuntimeError:
            scheduler.state = STATE_STOPPED


def get_jobs_list() -> list[dict]:
    """Retrieve list of scheduled jobs with status and next run times."""
    jobs = []
    for job in scheduler.get_jobs():
        jobs.append(
            {
                "id": job.id,
                "name": job.name,
                "next_run_time": job.next_run_time.isoformat() if job.next_run_time else None,
                "trigger": str(job.trigger),
                "is_active": not job.pause if hasattr(job, "pause") else True,
            }
        )
    return jobs
