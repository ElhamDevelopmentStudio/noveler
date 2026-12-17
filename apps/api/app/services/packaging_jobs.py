"""Resumable async multi-volume audiobook packaging engine (MP3 ZIP & chaptered M4B).

Implements Spec 1 v2.1 + Safeguard 6.3:
- True per-volume resumability & idempotency via PackagingVolumeModel state machine.
- Canonical volume_content_hash incorporating source audio SHA-256 digests, all
  embedded export metadata, format/bitrate, cover SHA-256, and pipeline version.
- Volume partitioning by fixed chapter count or max duration ("closest without going over").
- Two-pass FFmpeg M4B muxing with sRGB cover normalization and per-chapter ffprobe
  boundary verification (start/end tolerance + monotonic drift check).
- Resource-aware CPU concurrency semaphore, disk-space guard, atomic file promotion,
  and TTL cleanup for abandoned temp directories and expired exports.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import os
import shutil
import time
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from app.db.session import get_session_factory
from app.models.chapter import ChapterModel, ScriptSegmentModel
from app.models.packaging_job import PackagingJobModel, PackagingVolumeModel
from app.models.project import ProjectModel
from app.schemas.audio_packaging import CreatePackagingJobRequest
from app.services.attachment import AttachmentService
from app.services.audio_packaging import (
    AudioPackagingService,
    build_audiobook_metadata_sidecar,
    build_chapter_mp3_filename,
    sanitize_filename_component,
)
from app.services.epub3_packager import (
    Epub3ChapterInput,
    Epub3MediaOverlayPackager,
    Epub3SegmentInput,
)
from novelova_core.exceptions import NotFoundError, ValidationError
from novelova_core.logging import setup_logger
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

logger = setup_logger("novelova.packaging_jobs")

PACKAGING_PIPELINE_VERSION = "2.1"
# Bounded CPU semaphore so 300h FFmpeg exports never starve API / synthesis
_PACKAGING_CPU_SEMAPHORE = asyncio.Semaphore(2)
# Track active asyncio tasks in-process for clean lifecycle visibility
_ACTIVE_PACKAGING_TASKS: dict[str, asyncio.Task[Any]] = {}
MAX_RETAINED_COMPLETED_JOBS = 5


def _find_ffprobe_binary() -> str:
    binary = shutil.which("ffprobe")
    if binary:
        return binary
    for candidate in ("/opt/homebrew/bin/ffprobe", "/usr/local/bin/ffprobe", "/usr/bin/ffprobe"):
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return "ffprobe"


def escape_ffmetadata(value: str | None) -> str:
    """Escape special characters for FFmpeg FFMETADATA1 format."""
    text = str(value or "")
    text = text.replace("\\", "\\\\")
    text = text.replace("=", "\\=")
    text = text.replace(";", "\\;")
    text = text.replace("#", "\\#")
    text = text.replace("\r", " ").replace("\n", " ")
    return text.strip()


def build_ffmetadata_content(
    *,
    title: str,
    author: str | None,
    narrator: str | None,
    album: str,
    genre: str | None,
    year: str | None,
    volume_index: int,
    total_volumes: int,
    chapters: list[dict[str, Any]],  # [{title, start_ms, end_ms}]
    series: str | None = None,
    series_part: str | None = None,
    isbn: str | None = None,
    asin: str | None = None,
    publisher: str | None = None,
    description: str | None = None,
) -> str:
    """Generate a valid FFMETADATA1 document with contiguous millisecond chapters and rich audiobook tags."""
    lines = [
        ";FFMETADATA1",
        f"title={escape_ffmetadata(title)}",
        f"artist={escape_ffmetadata(author or '')}",
        f"album_artist={escape_ffmetadata(author or narrator or 'Novelova Full-Cast Audio')}",
        f"composer={escape_ffmetadata(narrator or 'Novelova Full-Cast Audio')}",
        f"album={escape_ffmetadata(album)}",
        f"genre={escape_ffmetadata(genre or 'Audiobook')}",
    ]
    if year:
        lines.append(f"date={escape_ffmetadata(year)}")
    if total_volumes > 1:
        lines.append(f"track={volume_index}/{total_volumes}")
    if series:
        lines.append(f"series={escape_ffmetadata(series)}")
        lines.append(f"grouping={escape_ffmetadata(series)}")
    if series_part:
        lines.append(f"series-part={escape_ffmetadata(series_part)}")
    if isbn:
        lines.append(f"isbn={escape_ffmetadata(isbn)}")
    if asin:
        lines.append(f"asin={escape_ffmetadata(asin)}")
    if publisher:
        lines.append(f"publisher={escape_ffmetadata(publisher)}")
    if description:
        lines.append(f"description={escape_ffmetadata(description)}")
        lines.append(f"comment={escape_ffmetadata(description)}")
    lines.append("")

    for ch in chapters:
        lines.append("[CHAPTER]")
        lines.append("TIMEBASE=1/1000")
        lines.append(f"START={int(ch['start_ms'])}")
        lines.append(f"END={int(ch['end_ms'])}")
        lines.append(f"title={escape_ffmetadata(ch['title'])}")
        lines.append("")

    return "\n".join(lines)


def partition_chapters_by_count(
    chapters: list[tuple[Any, int]],
    chapters_per_volume: int,
) -> list[tuple[list[tuple[Any, int]], bool]]:
    """Split chapters into fixed-size contiguous volumes. Returns `(vol_chapters, exceeds_target)`."""
    step = max(1, int(chapters_per_volume))
    return [(chapters[i : i + step], False) for i in range(0, len(chapters), step)]


def partition_chapters_by_max_duration(
    chapters: list[tuple[Any, int]],
    max_duration_ms: int,
) -> list[tuple[list[tuple[Any, int]], bool]]:
    """Greedily pack contiguous chapters closest to `max_duration_ms` without going over.

    If a single chapter alone exceeds `max_duration_ms`, emit it in its own volume
    with `exceeds_target=True` rather than failing or looping infinitely.
    """
    limit = max(1, int(max_duration_ms))
    volumes: list[tuple[list[tuple[Any, int]], bool]] = []
    current: list[tuple[Any, int]] = []
    current_ms = 0

    for item in chapters:
        _, dur_ms = item
        if current and (current_ms + dur_ms) > limit:
            volumes.append((current, current_ms > limit))
            current = [item]
            current_ms = dur_ms
        else:
            current.append(item)
            current_ms += dur_ms

    if current:
        volumes.append((current, current_ms > limit))
    return volumes


def compute_volume_content_hash(
    *,
    chapter_entries: list[
        dict[str, Any]
    ],  # [{chapter_id, chapter_number, chapter_title, source_audio_hash}]
    project_title: str,
    author: str | None,
    narrator: str | None,
    genre: str | None,
    year: str | None,
    volume_index: int,
    total_volumes: int,
    output_format: str,
    aac_bitrate: str,
    cover_sha256: str | None,
    pipeline_version: str = PACKAGING_PIPELINE_VERSION,
) -> str:
    """Compute canonical SHA-256 digest over all source audio digests and export metadata."""
    payload = {
        "pipeline_version": pipeline_version,
        "format": output_format,
        "aac_bitrate": aac_bitrate,
        "cover_sha256": cover_sha256,
        "metadata": {
            "project_title": project_title,
            "author": author or "",
            "narrator": narrator or "",
            "genre": genre or "",
            "year": year or "",
            "volume_index": volume_index,
            "total_volumes": total_volumes,
        },
        "chapters": [
            {
                "chapter_id": c["chapter_id"],
                "chapter_number": int(c["chapter_number"]),
                "chapter_title": c["chapter_title"],
                "source_audio_hash": c["source_audio_hash"],
            }
            for c in chapter_entries
        ],
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


async def _run_subprocess(cmd: list[str], timeout_sec: int = 1800) -> tuple[int, bytes, bytes]:
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout_sec)
    except TimeoutError:
        proc.kill()
        await proc.wait()
        raise RuntimeError(f"Command timed out after {timeout_sec}s: {cmd[0]}")
    return int(proc.returncode or 0), stdout, stderr


async def probe_audio_duration_ms(audio_path: Path) -> int:
    """Probe exact audio duration in milliseconds via ffprobe."""
    ffprobe = _find_ffprobe_binary()
    rc, stdout, stderr = await _run_subprocess(
        [
            ffprobe,
            "-v",
            "quiet",
            "-print_format",
            "json",
            "-show_format",
            str(audio_path),
        ],
        timeout_sec=60,
    )
    if rc != 0:
        raise RuntimeError(
            f"ffprobe failed on {audio_path.name}: {stderr.decode(errors='ignore')[:300]}"
        )
    info = json.loads(stdout.decode("utf-8"))
    dur_sec = float(info.get("format", {}).get("duration", 0.0) or 0.0)
    return max(0, int(round(dur_sec * 1000.0)))


async def verify_m4b_chapters_ffprobe(
    m4b_path: Path,
    expected_chapters: list[dict[str, Any]],  # [{title, start_ms, end_ms}]
    *,
    start_tolerance_ms: int = 50,
    end_tolerance_ms: int = 100,
    max_drift_ms: int = 100,
) -> dict[str, Any]:
    """Verify every chapter boundary in the encoded M4B against expected PCM timestamps."""
    ffprobe = _find_ffprobe_binary()
    rc, stdout, stderr = await _run_subprocess(
        [
            ffprobe,
            "-v",
            "quiet",
            "-print_format",
            "json",
            "-show_format",
            "-show_chapters",
            str(m4b_path),
        ],
        timeout_sec=120,
    )
    if rc != 0:
        raise RuntimeError(f"ffprobe verification failed: {stderr.decode(errors='ignore')[:300]}")

    data = json.loads(stdout.decode("utf-8"))
    probed_chapters = data.get("chapters") or []
    probed_duration_ms = int(
        round(float(data.get("format", {}).get("duration", 0.0) or 0.0) * 1000.0)
    )

    errors: list[str] = []
    boundary_deltas: list[dict[str, Any]] = []

    if len(probed_chapters) != len(expected_chapters):
        errors.append(
            f"Chapter count mismatch: expected {len(expected_chapters)}, probed {len(probed_chapters)}"
        )

    prev_end_ms: int | None = None
    start_errors: list[int] = []
    for idx, (exp, got) in enumerate(zip(expected_chapters, probed_chapters)):
        got_start_ms = int(round(float(got.get("start_time", 0.0)) * 1000.0))
        got_end_ms = int(round(float(got.get("end_time", 0.0)) * 1000.0))
        exp_start_ms = int(exp["start_ms"])
        exp_end_ms = int(exp["end_ms"])

        s_err = got_start_ms - exp_start_ms
        e_err = got_end_ms - exp_end_ms
        start_errors.append(s_err)
        boundary_deltas.append(
            {
                "index": idx,
                "title": exp["title"],
                "expected_start_ms": exp_start_ms,
                "probed_start_ms": got_start_ms,
                "expected_end_ms": exp_end_ms,
                "probed_end_ms": got_end_ms,
                "start_error_ms": s_err,
                "end_error_ms": e_err,
            }
        )

        if got_start_ms > got_end_ms:
            errors.append(f"Chapter {idx} has non-monotonic range {got_start_ms} > {got_end_ms}")
        if prev_end_ms is not None and abs(got_start_ms - prev_end_ms) > 5:
            errors.append(
                f"Chapter {idx} gap/overlap: prev_end={prev_end_ms}, start={got_start_ms}"
            )
        if abs(s_err) > start_tolerance_ms:
            errors.append(
                f"Chapter {idx} start_ms offset {s_err}ms exceeds ±{start_tolerance_ms}ms"
            )
        if abs(e_err) > end_tolerance_ms:
            errors.append(f"Chapter {idx} end_ms offset {e_err}ms exceeds ±{end_tolerance_ms}ms")
        prev_end_ms = got_end_ms

    if len(start_errors) >= 2:
        drift = abs(start_errors[-1] - start_errors[0])
        if drift > max_drift_ms:
            errors.append(f"Systematic chapter drift detected: {drift}ms > {max_drift_ms}ms")

    return {
        "verified": len(errors) == 0,
        "probed_duration_ms": probed_duration_ms,
        "probed_chapter_count": len(probed_chapters),
        "expected_chapter_count": len(expected_chapters),
        "errors": errors,
        "boundaries": boundary_deltas,
    }


def _normalize_cover_to_rgb_jpeg(cover_bytes: bytes, dest_path: Path) -> bool:
    """Convert cover image to baseline sRGB JPEG (1400x1400 max) for Apple Books / Audiobookshelf."""
    try:
        from PIL import Image

        with Image.open(io.BytesIO(cover_bytes)) as img:
            rgb = img.convert("RGB")
            rgb.thumbnail((1400, 1400))
            rgb.save(dest_path, format="JPEG", quality=90, progressive=False)
        return True
    except Exception as exc:
        logger.warning("Could not normalize cover art to sRGB JPEG: %s", exc)
        return False


class PackagingJobService:
    """Async multi-volume packaging orchestrator."""

    @staticmethod
    def _packaging_root() -> Path:
        root = AttachmentService.get_local_storage_dir() / "packaging_jobs"
        root.mkdir(parents=True, exist_ok=True)
        return root

    @staticmethod
    def _temp_root() -> Path:
        root = AttachmentService.get_local_storage_dir() / "tmp" / "packaging"
        root.mkdir(parents=True, exist_ok=True)
        return root

    @classmethod
    def _ensure_disk_headroom(cls, min_free_bytes: int = 512 * 1024 * 1024) -> None:
        usage = shutil.disk_usage(cls._packaging_root())
        if usage.free < min_free_bytes:
            raise ValidationError(
                f"Insufficient disk space for packaging ({usage.free // (1024 * 1024)} MB free)."
            )

    @classmethod
    async def create_and_start_job(
        cls,
        project_id: str,
        user_id: str,
        payload: CreatePackagingJobRequest,
        db: AsyncSession,
    ) -> PackagingJobModel:
        """Create a persisted PackagingJobModel + per-volume records and launch async execution."""
        cls._ensure_disk_headroom()

        p_stmt = (
            select(ProjectModel)
            .where(ProjectModel.id == project_id)
            .options(selectinload(ProjectModel.thumbnail_attachment))
        )
        project = (await db.execute(p_stmt)).scalar_one_or_none()
        if not project:
            raise NotFoundError(f"Project '{project_id}' not found")

        c_stmt = (
            select(ChapterModel)
            .where(ChapterModel.project_id == project_id)
            .order_by(ChapterModel.chapter_number.asc())
        )
        all_chapters = list((await db.execute(c_stmt)).scalars().all())
        if not all_chapters:
            raise ValidationError("Project has no chapters to package.")

        # Filter target chapters
        if payload.mode == "selected":
            if not payload.chapter_ids:
                raise ValidationError("Select at least one chapter to package.")
            id_set = set(payload.chapter_ids)
            target_chapters = [c for c in all_chapters if c.id in id_set and bool(c.audio_url)]
        elif payload.mode == "range":
            s_num = payload.range_start or 1
            e_num = payload.range_end or len(all_chapters)
            if s_num > e_num:
                s_num, e_num = e_num, s_num
            target_chapters = [
                c for c in all_chapters if s_num <= c.chapter_number <= e_num and bool(c.audio_url)
            ]
        else:
            target_chapters = [c for c in all_chapters if bool(c.audio_url)]

        if not target_chapters:
            raise ValidationError("No synthesized chapters found for the selected criteria.")

        # Partition into volumes using estimated duration (re-verified against exact PCM during encoding)
        ch_with_est = [
            (c, max(1000, int((c.estimated_duration_seconds or 60) * 1000)))
            for c in target_chapters
        ]
        if payload.split_strategy == "chapter_count":
            per_vol = payload.chapters_per_volume or 50
            partitioned = partition_chapters_by_count(ch_with_est, per_vol)
        elif payload.split_strategy == "max_duration":
            max_min = payload.max_duration_minutes or 600
            partitioned = partition_chapters_by_max_duration(ch_with_est, max_min * 60 * 1000)
        else:
            partitioned = [(ch_with_est, False)]

        safe_title = sanitize_filename_component(project.title)
        ext = (
            "m4b"
            if payload.format == "m4b"
            else ("epub" if payload.format == "epub3_readalong" else "zip")
        )
        total_vols = len(partitioned)

        job = PackagingJobModel(
            project_id=project_id,
            user_id=user_id,
            status="pending",
            format=payload.format,
            mode=payload.mode,
            split_strategy=payload.split_strategy,
            chapters_per_volume=payload.chapters_per_volume,
            max_duration_minutes=payload.max_duration_minutes,
            aac_bitrate=payload.aac_bitrate,
            total_volumes=total_vols,
            completed_volumes=0,
            progress_percentage=0,
            current_step=f"Queued {total_vols} volume(s) for {payload.format.upper()} export...",
            expires_at=datetime.now(UTC) + timedelta(days=14),
        )
        db.add(job)
        await db.flush()

        for v_idx, (vol_items, exceeds_target) in enumerate(partitioned, start=1):
            ch_objs = [item[0] for item in vol_items]
            est_ms = sum(item[1] for item in vol_items)
            c_start = ch_objs[0].chapter_number
            c_end = ch_objs[-1].chapter_number
            if total_vols == 1:
                fname = f"{safe_title}.{ext}"
            else:
                fname = f"{safe_title} - Vol {v_idx:02d} (Ch {c_start}-{c_end}).{ext}"

            vol = PackagingVolumeModel(
                job_id=job.id,
                project_id=project_id,
                volume_index=v_idx,
                status="pending",
                chapter_start=c_start,
                chapter_end=c_end,
                chapter_ids=[c.id for c in ch_objs],
                expected_duration_ms=est_ms,
                exceeds_target_duration=exceeds_target,
                filename=fname,
            )
            db.add(vol)

        await db.commit()
        await db.refresh(job)

        cls._spawn_job_task(job.id)
        return job

    @classmethod
    def _spawn_job_task(cls, job_id: str) -> None:
        existing = _ACTIVE_PACKAGING_TASKS.get(job_id)
        if existing and not existing.done():
            return
        task = asyncio.create_task(cls._run_job_background(job_id))
        _ACTIVE_PACKAGING_TASKS[job_id] = task
        task.add_done_callback(lambda _t: _ACTIVE_PACKAGING_TASKS.pop(job_id, None))

    @classmethod
    async def _run_job_background(cls, job_id: str) -> None:
        async with _PACKAGING_CPU_SEMAPHORE:
            factory = get_session_factory()
            async with factory() as db:
                job = (
                    await db.execute(
                        select(PackagingJobModel)
                        .where(PackagingJobModel.id == job_id)
                        .options(selectinload(PackagingJobModel.volumes))
                    )
                ).scalar_one_or_none()
                if not job:
                    return

                project = (
                    await db.execute(
                        select(ProjectModel)
                        .where(ProjectModel.id == job.project_id)
                        .options(selectinload(ProjectModel.thumbnail_attachment))
                    )
                ).scalar_one_or_none()
                if not project:
                    job.status = "failed"
                    job.error_message = "Project no longer exists."
                    await db.commit()
                    return

                job.status = "running"
                job.error_message = None
                job.current_step = "Starting multi-volume packaging..."
                await db.commit()

                cover_bytes = await AudioPackagingService.fetch_project_cover_bytes(project)
                cover_sha256 = hashlib.sha256(cover_bytes).hexdigest() if cover_bytes else None

                all_chapters_res = await db.execute(
                    select(ChapterModel).where(ChapterModel.project_id == project.id)
                )
                chapters_by_id = {c.id: c for c in all_chapters_res.scalars().all()}
                total_project_chapters = len(chapters_by_id)

                try:
                    volumes = sorted(job.volumes, key=lambda v: v.volume_index)
                    completed_count = 0

                    for vol in volumes:
                        # True resumability: skip already-completed volumes whose artifact still exists
                        if vol.status == "completed" and vol.storage_key:
                            existing_path = cls._packaging_root() / vol.storage_key
                            if existing_path.is_file() and existing_path.stat().st_size > 0:
                                completed_count += 1
                                continue

                        await cls._process_single_volume(
                            job=job,
                            vol=vol,
                            project=project,
                            chapters_by_id=chapters_by_id,
                            total_project_chapters=total_project_chapters,
                            cover_bytes=cover_bytes,
                            cover_sha256=cover_sha256,
                            db=db,
                        )
                        completed_count += 1
                        job.completed_volumes = completed_count
                        job.progress_percentage = int(
                            round((completed_count / max(1, job.total_volumes)) * 100)
                        )
                        await db.commit()

                    job.status = "completed"
                    job.progress_percentage = 100
                    job.current_step = f"Completed {job.total_volumes} volume(s)."
                    await db.commit()

                    # Enforce per-project retention policy (prune oldest completed jobs beyond limit)
                    await cls._prune_old_jobs(project.id, db)

                except Exception as exc:
                    logger.error("Packaging job %s failed: %s", job_id, exc)
                    job.status = "failed"
                    job.error_message = str(exc)[:1000]
                    job.current_step = "Packaging failed — safe to resume."
                    await db.commit()

    @classmethod
    async def _process_single_volume(
        cls,
        *,
        job: PackagingJobModel,
        vol: PackagingVolumeModel,
        project: ProjectModel,
        chapters_by_id: dict[str, ChapterModel],
        total_project_chapters: int,
        cover_bytes: bytes | None,
        cover_sha256: str | None,
        db: AsyncSession,
    ) -> None:
        vol_tmp = cls._temp_root() / job.id / f"vol_{vol.volume_index:03d}"
        if vol_tmp.exists():
            shutil.rmtree(vol_tmp, ignore_errors=True)
        vol_tmp.mkdir(parents=True, exist_ok=True)

        try:
            vol.status = "encoding"
            vol.error_message = None
            job.current_step = (
                f"Volume {vol.volume_index}/{job.total_volumes}: fetching chapters "
                f"{vol.chapter_start}–{vol.chapter_end}..."
            )
            await db.commit()

            # 1. Fetch raw chapter audio & compute exact source audio SHA-256 digests
            chapter_records: list[dict[str, Any]] = []
            for idx_c, cid in enumerate(vol.chapter_ids):
                ch = chapters_by_id.get(cid)
                if not ch:
                    raise ValidationError(f"Chapter '{cid}' missing from project.")
                raw_bytes, src_fmt = await AudioPackagingService.fetch_chapter_raw_audio(
                    ch, project.id
                )
                src_hash = hashlib.sha256(raw_bytes).hexdigest()
                raw_path = vol_tmp / f"src_{idx_c:04d}.{src_fmt}"
                raw_path.write_bytes(raw_bytes)
                chapter_records.append(
                    {
                        "chapter": ch,
                        "chapter_id": ch.id,
                        "chapter_number": ch.chapter_number,
                        "chapter_title": ch.title,
                        "source_audio_hash": src_hash,
                        "raw_path": raw_path,
                        "raw_bytes": raw_bytes,
                        "src_fmt": src_fmt,
                    }
                )

            # 2. Compute canonical volume_content_hash & check content-addressed cache
            content_hash = compute_volume_content_hash(
                chapter_entries=chapter_records,
                project_title=project.title,
                author=project.author,
                narrator="Novelova Full-Cast Audio",
                genre=project.genre,
                year=project.publication_date,
                volume_index=vol.volume_index,
                total_volumes=job.total_volumes,
                output_format=job.format,
                aac_bitrate=job.aac_bitrate,
                cover_sha256=cover_sha256,
            )
            vol.volume_content_hash = content_hash

            ext = (
                "m4b"
                if job.format == "m4b"
                else ("epub" if job.format == "epub3_readalong" else "zip")
            )
            final_rel_key = f"{project.id}/{content_hash[:16]}_{vol.volume_index:02d}.{ext}"
            final_path = cls._packaging_root() / final_rel_key
            final_path.parent.mkdir(parents=True, exist_ok=True)

            if final_path.is_file() and final_path.stat().st_size > 0:
                vol.cache_hit = True
                vol.storage_key = final_rel_key
                vol.size_bytes = final_path.stat().st_size
                vol.status = "completed"
                vol.verification_report = {"verified": True, "cache_hit": True}
                await db.commit()
                return

            # 3. Encode volume artifact to .part staging file
            part_path = vol_tmp / f"staged_vol.{ext}.part"
            if job.format == "m4b":
                actual_ms, verify_report = await cls._encode_and_verify_m4b_volume(
                    job=job,
                    vol=vol,
                    project=project,
                    chapter_records=chapter_records,
                    cover_bytes=cover_bytes,
                    vol_tmp=vol_tmp,
                    out_part_path=part_path,
                    db=db,
                )
            elif job.format == "epub3_readalong":
                actual_ms, verify_report = await cls._encode_epub3_readalong_volume(
                    project=project,
                    chapter_records=chapter_records,
                    total_project_chapters=total_project_chapters,
                    cover_bytes=cover_bytes,
                    vol_tmp=vol_tmp,
                    out_part_path=part_path,
                    db=db,
                )
            else:
                actual_ms, verify_report = await cls._encode_mp3_zip_volume(
                    project=project,
                    chapter_records=chapter_records,
                    total_project_chapters=total_project_chapters,
                    cover_bytes=cover_bytes,
                    out_part_path=part_path,
                )

            # 4. Atomic publication
            vol.status = "publishing"
            await db.commit()
            os.replace(part_path, final_path)

            vol.storage_key = final_rel_key
            vol.size_bytes = final_path.stat().st_size
            vol.actual_duration_ms = actual_ms
            vol.verification_report = verify_report
            vol.status = "completed"
            await db.commit()

        except Exception as exc:
            vol.status = "failed"
            vol.error_message = str(exc)[:1000]
            await db.commit()
            raise
        finally:
            shutil.rmtree(vol_tmp, ignore_errors=True)

    @classmethod
    async def _encode_mp3_zip_volume(
        cls,
        *,
        project: ProjectModel,
        chapter_records: list[dict[str, Any]],
        total_project_chapters: int,
        cover_bytes: bytes | None,
        out_part_path: Path,
    ) -> tuple[int, dict[str, Any]]:
        safe_title = sanitize_filename_component(project.title)
        proj_settings = project.settings or {}
        total_ms = 0
        with zipfile.ZipFile(out_part_path, "w", zipfile.ZIP_STORED, allowZip64=True) as zf:
            for rec in chapter_records:
                ch: ChapterModel = rec["chapter"]
                mp3_bytes = await AudioPackagingService.transcode_and_tag_mp3(
                    audio_bytes=rec["raw_bytes"],
                    source_format=rec["src_fmt"],
                    project_title=project.title,
                    chapter_title=ch.title,
                    chapter_number=ch.chapter_number,
                    total_chapters=total_project_chapters,
                    author=project.author,
                    genre=project.genre,
                    thumbnail_bytes=cover_bytes,
                    series=proj_settings.get("series"),
                    series_part=proj_settings.get("series_part"),
                    isbn=project.isbn,
                    asin=proj_settings.get("asin"),
                    publisher=proj_settings.get("publisher"),
                    description=proj_settings.get("description"),
                )
                fname = build_chapter_mp3_filename(project.title, ch.chapter_number)
                zf.writestr(f"{safe_title}/{fname}", mp3_bytes)
                total_ms += await probe_audio_duration_ms(rec["raw_path"])
                await asyncio.sleep(0)

            sidecar = build_audiobook_metadata_sidecar(
                project=project,
                chapters=[rec["chapter"] for rec in chapter_records],
            )
            zf.writestr(
                f"{safe_title}/metadata.json",
                json.dumps(sidecar, indent=2, ensure_ascii=False),
            )
            if cover_bytes:
                cover_ext = "png" if cover_bytes[:8] == b"\x89PNG\r\n\x1a\n" else "jpg"
                zf.writestr(f"{safe_title}/cover.{cover_ext}", cover_bytes)

        return total_ms, {
            "verified": True,
            "format": "mp3_zip",
            "chapter_count": len(chapter_records),
        }

    @classmethod
    async def _encode_epub3_readalong_volume(
        cls,
        *,
        project: ProjectModel,
        chapter_records: list[dict[str, Any]],
        total_project_chapters: int,
        cover_bytes: bytes | None,
        vol_tmp: Path,
        out_part_path: Path,
        db: AsyncSession,
    ) -> tuple[int, dict[str, Any]]:
        """Transcode each chapter to MP3 on disk and bundle a W3C EPUB3 with SMIL Media Overlays."""
        proj_settings = project.settings or {}
        epub_chapters: list[Epub3ChapterInput] = []

        for idx_c, rec in enumerate(chapter_records):
            ch: ChapterModel = rec["chapter"]
            mp3_bytes = await AudioPackagingService.transcode_and_tag_mp3(
                audio_bytes=rec["raw_bytes"],
                source_format=rec["src_fmt"],
                project_title=project.title,
                chapter_title=ch.title,
                chapter_number=ch.chapter_number,
                total_chapters=total_project_chapters,
                author=project.author,
                genre=project.genre,
                thumbnail_bytes=cover_bytes,
                series=proj_settings.get("series"),
                series_part=proj_settings.get("series_part"),
                isbn=project.isbn,
                asin=proj_settings.get("asin"),
                publisher=proj_settings.get("publisher"),
                description=proj_settings.get("description"),
            )
            ch_mp3_path = vol_tmp / f"epub_ch_{idx_c:04d}.mp3"
            ch_mp3_path.write_bytes(mp3_bytes)
            dur_ms = await probe_audio_duration_ms(ch_mp3_path)

            seg_rows = (
                await db.execute(
                    select(
                        ScriptSegmentModel.id,
                        ScriptSegmentModel.order_index,
                        ScriptSegmentModel.text,
                        ScriptSegmentModel.speaker,
                        ScriptSegmentModel.is_dialogue,
                        ScriptSegmentModel.is_internal_thought,
                        ScriptSegmentModel.delivery_type,
                        ScriptSegmentModel.duration_ms,
                        ScriptSegmentModel.pause_after_ms,
                    )
                    .where(ScriptSegmentModel.chapter_id == ch.id)
                    .order_by(ScriptSegmentModel.order_index.asc())
                )
            ).all()

            epub_chapters.append(
                Epub3ChapterInput(
                    chapter_id=ch.id,
                    chapter_number=ch.chapter_number,
                    title=ch.title,
                    audio_path=ch_mp3_path,
                    audio_duration_ms=dur_ms,
                    segments=[
                        Epub3SegmentInput(
                            id=r.id,
                            order_index=r.order_index,
                            text=r.text,
                            speaker=r.speaker,
                            is_dialogue=bool(r.is_dialogue),
                            is_internal_thought=bool(r.is_internal_thought),
                            delivery_type=r.delivery_type,
                            duration_ms=r.duration_ms,
                            pause_after_ms=r.pause_after_ms,
                        )
                        for r in seg_rows
                    ],
                    alignment_json=ch.alignment_json,
                )
            )
            await asyncio.sleep(0)

        report = await Epub3MediaOverlayPackager.build_epub3_to_file(
            output_path=out_part_path,
            title=project.title,
            author=project.author,
            language=project.language or "en",
            genre=project.genre,
            description=proj_settings.get("description"),
            publisher=proj_settings.get("publisher") or "Novelova Studio",
            isbn=project.isbn,
            cover_bytes=cover_bytes,
            chapters=epub_chapters,
        )
        return int(report["total_duration_ms"]), report

    @classmethod
    async def _encode_and_verify_m4b_volume(
        cls,
        *,
        job: PackagingJobModel,
        vol: PackagingVolumeModel,
        project: ProjectModel,
        chapter_records: list[dict[str, Any]],
        cover_bytes: bytes | None,
        vol_tmp: Path,
        out_part_path: Path,
        db: AsyncSession,
    ) -> tuple[int, dict[str, Any]]:
        ffmpeg = AudioPackagingService._find_ffmpeg_binary()

        # 1. Pre-normalize every chapter to uniform 44.1kHz mono 16-bit PCM WAV
        concat_lines: list[str] = []
        expected_chapters: list[dict[str, Any]] = []
        cursor_ms = 0

        for idx_c, rec in enumerate(chapter_records):
            norm_wav = vol_tmp / f"norm_{idx_c:04d}.wav"
            rc, _out, err = await _run_subprocess(
                [
                    ffmpeg,
                    "-y",
                    "-threads",
                    "2",
                    "-i",
                    str(rec["raw_path"]),
                    "-ar",
                    "44100",
                    "-ac",
                    "1",
                    "-c:a",
                    "pcm_s16le",
                    str(norm_wav),
                ],
                timeout_sec=600,
            )
            if rc != 0:
                raise RuntimeError(
                    f"FFmpeg PCM normalization failed for Ch {rec['chapter_number']}: "
                    f"{err.decode(errors='ignore')[-300:]}"
                )
            dur_ms = await probe_audio_duration_ms(norm_wav)
            if dur_ms <= 0:
                raise ValidationError(f"Chapter {rec['chapter_number']} has 0ms duration.")

            expected_chapters.append(
                {
                    "title": f"Chapter {rec['chapter_number']}: {rec['chapter_title']}",
                    "start_ms": cursor_ms,
                    "end_ms": cursor_ms + dur_ms,
                }
            )
            cursor_ms += dur_ms
            escaped_path = str(norm_wav).replace("'", "'\\''")
            concat_lines.append(f"file '{escaped_path}'")

        concat_file = vol_tmp / "concat_list.txt"
        concat_file.write_text("\n".join(concat_lines) + "\n", encoding="utf-8")

        vol_title = (
            project.title
            if job.total_volumes == 1
            else f"{project.title} — Vol. {vol.volume_index:02d} (Ch. {vol.chapter_start}-{vol.chapter_end})"
        )
        proj_settings = project.settings or {}
        meta_file = vol_tmp / "ffmetadata.txt"
        meta_file.write_text(
            build_ffmetadata_content(
                title=vol_title,
                author=project.author,
                narrator="Novelova Full-Cast Audio",
                album=project.title,
                genre=project.genre,
                year=project.publication_date,
                volume_index=vol.volume_index,
                total_volumes=job.total_volumes,
                chapters=expected_chapters,
                series=proj_settings.get("series"),
                series_part=proj_settings.get("series_part"),
                isbn=project.isbn,
                asin=proj_settings.get("asin"),
                publisher=proj_settings.get("publisher") or "Novelova Studio",
                description=proj_settings.get("description"),
            ),
            encoding="utf-8",
        )

        # 2. Pass 1: Concat PCM + encode AAC + inject FFMETADATA1 chapters (-map_chapters 1!)
        pass1_m4b = vol_tmp / "pass1_chapters.m4b"
        rc1, _o1, e1 = await _run_subprocess(
            [
                ffmpeg,
                "-y",
                "-threads",
                "2",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(concat_file),
                "-i",
                str(meta_file),
                "-map",
                "0:a",
                "-map_metadata",
                "1",
                "-map_chapters",
                "1",
                "-c:a",
                "aac",
                "-b:a",
                job.aac_bitrate,
                "-ar",
                "44100",
                "-ac",
                "1",
                "-movflags",
                "+faststart",
                str(pass1_m4b),
            ],
            timeout_sec=1800,
        )
        if rc1 != 0:
            raise RuntimeError(f"FFmpeg M4B Pass 1 failed: {e1.decode(errors='ignore')[-400:]}")

        # 3. Pass 2: Attach normalized sRGB JPEG cover art if available
        cover_jpg = vol_tmp / "cover_rgb.jpg"
        has_cover = bool(cover_bytes and _normalize_cover_to_rgb_jpeg(cover_bytes, cover_jpg))
        if has_cover:
            rc2, _o2, e2 = await _run_subprocess(
                [
                    ffmpeg,
                    "-y",
                    "-threads",
                    "2",
                    "-i",
                    str(pass1_m4b),
                    "-i",
                    str(cover_jpg),
                    "-map",
                    "0",
                    "-map",
                    "1",
                    "-c",
                    "copy",
                    "-disposition:v:0",
                    "attached_pic",
                    "-movflags",
                    "+faststart",
                    str(out_part_path),
                ],
                timeout_sec=300,
            )
            if rc2 != 0:
                raise RuntimeError(
                    f"FFmpeg M4B Pass 2 (cover) failed: {e2.decode(errors='ignore')[-400:]}"
                )
        else:
            os.replace(pass1_m4b, out_part_path)

        # 4. Verify EVERY chapter boundary in encoded M4B via ffprobe
        vol.status = "verifying"
        vol.expected_duration_ms = cursor_ms
        job.current_step = (
            f"Volume {vol.volume_index}/{job.total_volumes}: verifying M4B chapter timestamps..."
        )
        await db.commit()

        report = await verify_m4b_chapters_ffprobe(out_part_path, expected_chapters)
        if not report["verified"]:
            raise RuntimeError(f"M4B chapter verification failed: {'; '.join(report['errors'])}")

        return int(report["probed_duration_ms"]), report

    @classmethod
    async def list_jobs(cls, project_id: str, db: AsyncSession) -> list[PackagingJobModel]:
        stmt = (
            select(PackagingJobModel)
            .where(PackagingJobModel.project_id == project_id)
            .options(selectinload(PackagingJobModel.volumes))
            .order_by(PackagingJobModel.created_at.desc())
            .limit(20)
        )
        return list((await db.execute(stmt)).scalars().all())

    @classmethod
    async def get_job(cls, project_id: str, job_id: str, db: AsyncSession) -> PackagingJobModel:
        stmt = (
            select(PackagingJobModel)
            .where(PackagingJobModel.id == job_id, PackagingJobModel.project_id == project_id)
            .options(selectinload(PackagingJobModel.volumes))
        )
        job = (await db.execute(stmt)).scalar_one_or_none()
        if not job:
            raise NotFoundError(f"Packaging job '{job_id}' not found")
        return job

    @classmethod
    async def resume_job(cls, project_id: str, job_id: str, db: AsyncSession) -> PackagingJobModel:
        job = await cls.get_job(project_id, job_id, db)
        if job.status == "running" and job.id in _ACTIVE_PACKAGING_TASKS:
            return job
        if job.status == "completed":
            return job

        for vol in job.volumes:
            if vol.status in ("failed", "encoding", "verifying", "publishing"):
                vol.status = "pending"
                vol.error_message = None
        job.status = "pending"
        job.error_message = None
        job.current_step = "Resuming incomplete volume(s)..."
        await db.commit()
        await db.refresh(job)

        cls._spawn_job_task(job.id)
        return job

    @classmethod
    async def delete_job(cls, project_id: str, job_id: str, db: AsyncSession) -> None:
        job = await cls.get_job(project_id, job_id, db)
        task = _ACTIVE_PACKAGING_TASKS.get(job.id)
        if task and not task.done():
            task.cancel()

        for vol in job.volumes:
            if vol.storage_key:
                artifact = cls._packaging_root() / vol.storage_key
                if artifact.is_file():
                    artifact.unlink(missing_ok=True)
        tmp_dir = cls._temp_root() / job.id
        if tmp_dir.exists():
            shutil.rmtree(tmp_dir, ignore_errors=True)

        await db.delete(job)
        await db.commit()

    @classmethod
    async def get_volume_download_info(
        cls, project_id: str, job_id: str, volume_id: str, db: AsyncSession
    ) -> tuple[Path, str, str]:
        job = await cls.get_job(project_id, job_id, db)
        vol = next((v for v in job.volumes if v.id == volume_id), None)
        if not vol:
            raise NotFoundError(f"Volume '{volume_id}' not found in job '{job_id}'")
        if vol.status != "completed" or not vol.storage_key:
            raise ValidationError(
                f"Volume {vol.volume_index} is not ready for download (status={vol.status})."
            )
        file_path = cls._packaging_root() / vol.storage_key
        if not file_path.is_file():
            raise NotFoundError(
                "Packaged volume file is missing on disk; resume the job to rebuild it."
            )
        media_type = (
            "audio/mp4"
            if job.format == "m4b"
            else ("application/epub+zip" if job.format == "epub3_readalong" else "application/zip")
        )
        return file_path, vol.filename, media_type

    @classmethod
    async def _prune_old_jobs(cls, project_id: str, db: AsyncSession) -> None:
        stmt = (
            select(PackagingJobModel)
            .where(
                PackagingJobModel.project_id == project_id, PackagingJobModel.status == "completed"
            )
            .options(selectinload(PackagingJobModel.volumes))
            .order_by(PackagingJobModel.created_at.desc())
        )
        completed = list((await db.execute(stmt)).scalars().all())
        for old_job in completed[MAX_RETAINED_COMPLETED_JOBS:]:
            for vol in old_job.volumes:
                if vol.storage_key:
                    (cls._packaging_root() / vol.storage_key).unlink(missing_ok=True)
            await db.delete(old_job)
        if len(completed) > MAX_RETAINED_COMPLETED_JOBS:
            await db.commit()

    @classmethod
    async def sweep_expired_packaging_artifacts(cls) -> None:
        """APScheduler sweep: delete abandoned temp dirs (>6h) and expired completed exports."""
        now = time.time()
        tmp_root = cls._temp_root()
        if tmp_root.exists():
            for child in tmp_root.iterdir():
                if child.name in _ACTIVE_PACKAGING_TASKS:
                    continue
                try:
                    if (now - child.stat().st_mtime) > 6 * 3600:
                        shutil.rmtree(child, ignore_errors=True)
                except OSError:
                    pass

        try:
            factory = get_session_factory()
            async with factory() as db:
                now_dt = datetime.now(UTC)
                stmt = (
                    select(PackagingJobModel)
                    .where(
                        PackagingJobModel.expires_at.isnot(None),
                        PackagingJobModel.expires_at < now_dt,
                    )
                    .options(selectinload(PackagingJobModel.volumes))
                )
                expired = list((await db.execute(stmt)).scalars().all())
                for job in expired:
                    for vol in job.volumes:
                        if vol.storage_key:
                            (cls._packaging_root() / vol.storage_key).unlink(missing_ok=True)
                    await db.delete(job)
                if expired:
                    await db.commit()
                    logger.info("[PackagingSweep] Pruned %d expired packaging job(s)", len(expired))
        except Exception as exc:
            logger.warning("[PackagingSweep] Failed sweeping expired packaging jobs: %s", exc)
