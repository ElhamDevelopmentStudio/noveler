from __future__ import annotations

import asyncio
import gc
import io
import json
import os
import re
import shutil
import tempfile
import time
import zipfile
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.db.session import get_session_factory
from app.models.chapter import ChapterModel, ScriptSegmentModel
from app.models.character import CharacterModel
from app.models.project import ProjectModel
from app.schemas.tagged_dataset import TaggedProjectSummaryResponse
from app.services.attachment import AttachmentService
from novelova_core.exceptions import NotFoundError
from novelova_core.logging import setup_logger
from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

logger = setup_logger("novelova.dataset_exporter")

TAGGED_STATUSES = ("tagged", "synthesizing", "complete", "completed", "in_production")

# Bounded chunk sizes to keep RAM flat (~10-20 MB) even on multi-million/billion-line exports
CHAPTER_PAGE_SIZE = 10
SEGMENT_CHUNK_SIZE = 500
ZIP_STREAM_COPY_BYTES = 256 * 1024  # 256 KB per disk-to-zip copy slice
ZIP_COPY_YIELD_EVERY_BYTES = 4 * 1024 * 1024  # Pause & check VPS load every 4 MB copied
ZIP_COMPRESS_LEVEL = 1  # Fast zlib level 1: ~4-5x less CPU than level 6 while compressing well
MIN_FREE_DISK_BYTES = 512 * 1024 * 1024  # 512 MB safety floor so exports never fill VPS disk
PROGRESS_UPDATE_INTERVAL_SEC = 2.0

# Serialize heavy dataset exports so concurrent requests never multiply VPS CPU/RAM/IO load
_EXPORT_SEMAPHORE = asyncio.Semaphore(1)

ProgressCallback = Callable[[float, str], Awaitable[None]]
CancelCheckCallback = Callable[[], Awaitable[bool]]


class ExportCancelledError(asyncio.CancelledError):
    """Raised when an in-flight dataset export is cancelled cooperatively."""


@dataclass(frozen=True, slots=True)
class _SegmentRow:
    id: str
    order_index: int
    text: str
    delivery_type: str
    continuation_type: str
    speaker: str | None
    speaker_gender: str | None
    emotion: str | None
    is_dialogue: bool
    is_internal_thought: bool
    raw_speaker_tag: str | None
    dialogue_chain_id: str | None


@dataclass(frozen=True, slots=True)
class _ChapterHeader:
    id: str
    chapter_number: int
    title: str
    word_count: int
    order_index: int


@dataclass(frozen=True, slots=True)
class DatasetExportResult:
    archive_path: Path
    archive_name: str
    size_bytes: int
    total_projects: int
    total_chapters: int
    total_segments: int
    total_dialogues: int
    fine_tuning_samples: int


def slugify(text: str) -> str:
    """Generate clean slug safe for directory and file names."""
    clean = re.sub(r"[^\w\s\-]", "", text).strip()
    return re.sub(r"[\s\-]+", "_", clean) or "dataset"


def _read_vps_pressure() -> tuple[float, float | None]:
    """Return (normalized_1m_load_ratio, mem_available_ratio_or_none).

    Uses lightweight stdlib/procfs probes with zero external dependencies.
    """
    load_ratio = 0.0
    try:
        load_1m = os.getloadavg()[0]
        cpu_count = max(1, os.cpu_count() or 1)
        load_ratio = load_1m / cpu_count
    except (AttributeError, OSError):
        load_ratio = 0.0

    mem_avail_ratio: float | None = None
    meminfo = Path("/proc/meminfo")
    if meminfo.exists():
        try:
            mem_total = 0
            mem_avail = 0
            with meminfo.open("r", encoding="utf-8") as fp:
                for line in fp:
                    if line.startswith("MemTotal:"):
                        mem_total = int(line.split()[1])
                    elif line.startswith("MemAvailable:"):
                        mem_avail = int(line.split()[1])
                    if mem_total and mem_avail:
                        break
            if mem_total > 0:
                mem_avail_ratio = mem_avail / mem_total
        except (OSError, ValueError):
            mem_avail_ratio = None

    return load_ratio, mem_avail_ratio


async def _pace_for_vps_health(*, throttle_enabled: bool = True) -> float:
    """Yield to the event loop and adaptively back off when the VPS is busy.

    Ensures concurrent synthesis (Kaggle/Colab callbacks), tagging, and API requests
    always take priority over background dataset exports.
    """
    if not throttle_enabled:
        await asyncio.sleep(0)
        return 0.0

    load_ratio, mem_avail_ratio = _read_vps_pressure()

    if mem_avail_ratio is not None and mem_avail_ratio < 0.12:
        gc.collect()
        delay = 1.0
    elif load_ratio >= 1.0:
        delay = 0.60
    elif load_ratio >= 0.70:
        delay = 0.25
    elif load_ratio >= 0.45:
        delay = 0.08
    else:
        delay = 0.015

    await asyncio.sleep(delay)
    return delay


def _ensure_disk_headroom(path: Path, min_free_bytes: int = MIN_FREE_DISK_BYTES) -> None:
    """Abort cleanly before exhausting VPS disk space."""
    try:
        usage = shutil.disk_usage(path)
    except OSError:
        return
    if usage.free < min_free_bytes:
        free_mb = usage.free // (1024 * 1024)
        req_mb = min_free_bytes // (1024 * 1024)
        raise RuntimeError(
            f"Insufficient free disk space to safely continue dataset export "
            f"({free_mb} MB free, minimum {req_mb} MB required)."
        )


def _format_segment_json(s: _SegmentRow) -> str:
    return json.dumps(
        {
            "order_index": s.order_index,
            "text": s.text,
            "delivery_type": s.delivery_type,
            "continuation_type": s.continuation_type,
            "speaker": s.speaker,
            "speaker_gender": s.speaker_gender,
            "emotion": s.emotion or "neutral",
            "is_dialogue": s.is_dialogue,
            "is_internal_thought": s.is_internal_thought,
            "raw_speaker_tag": s.raw_speaker_tag,
            "dialogue_chain_id": s.dialogue_chain_id,
        },
        ensure_ascii=False,
        separators=(",", ":"),
    )


def _format_sliding_window_jsonl(
    *,
    p_slug: str,
    project_title: str,
    narrative_pov: dict[str, Any],
    char_roster_top30: list[dict[str, Any]],
    chapter_number: int,
    window_idx: int,
    window: list[_SegmentRow],
) -> str | None:
    window_dialogue = [s for s in window if s.is_dialogue]
    if not window_dialogue:
        return None

    transcript_input = [
        {
            "segment_id": s.id,
            "order_index": s.order_index,
            "type": "dialogue" if s.is_dialogue else s.delivery_type,
            "text": s.text,
        }
        for s in window
    ]
    dialogue_targets = [
        {
            "segment_id": s.id,
            "order_index": s.order_index,
            "text": s.text,
        }
        for s in window_dialogue
    ]
    ground_truth_attributions = [
        {
            "segment_id": s.id,
            "speaker": s.speaker or "General Male",
            "gender": s.speaker_gender or "male",
            "delivery_type": s.delivery_type,
            "emotion": s.emotion or "neutral",
            "is_internal_thought": s.is_internal_thought,
        }
        for s in window_dialogue
    ]

    prompt_user_content = {
        "novel_context": {
            "title": project_title,
            "narrative_pov": narrative_pov,
        },
        "character_bible": char_roster_top30,
        "scene_transcript": transcript_input,
        "dialogue_targets": dialogue_targets,
    }

    sample_line = {
        "id": f"{p_slug}_ch{chapter_number:03d}_w{window_idx:03d}",
        "messages": [
            {
                "role": "system",
                "content": (
                    "You are an expert dialogue attribution engine. "
                    "Given a narrative scene transcript and character dossier, "
                    "attribute the exact speaker, gender, delivery type, and emotion for each target dialogue turn."
                ),
            },
            {
                "role": "user",
                "content": json.dumps(
                    prompt_user_content, ensure_ascii=False, separators=(",", ":")
                ),
            },
            {
                "role": "assistant",
                "content": json.dumps(
                    {"attributions": ground_truth_attributions},
                    ensure_ascii=False,
                    separators=(",", ":"),
                ),
            },
        ],
    }
    return json.dumps(sample_line, ensure_ascii=False, separators=(",", ":"))


def _format_segment_txt_lines(s: _SegmentRow) -> str:
    if s.is_dialogue or s.delivery_type == "dialogue":
        speaker_str = s.speaker or "General Character"
        gender_str = f" ({s.speaker_gender})" if s.speaker_gender else ""
        emo_str = f" | EMOTION: {s.emotion}" if s.emotion else ""
        return (
            f"[{s.order_index:04d}] [DIALOGUE | SPEAKER: {speaker_str}{gender_str}{emo_str}]\n"
            f"{s.text}\n\n"
        )
    if s.delivery_type == "internal_thought" or s.is_internal_thought:
        return f"[{s.order_index:04d}] [THOUGHT | SPEAKER: {s.speaker or 'Narrator'}]\n{s.text}\n\n"
    if s.delivery_type == "system_prompt":
        return f"[{s.order_index:04d}] [SYSTEM PROMPT]\n{s.text}\n\n"
    return f"[{s.order_index:04d}] [NARRATION]\n{s.text}\n\n"


def _write_chapter_json_to_zip_sync(
    *,
    zf: zipfile.ZipFile,
    arcname: str,
    prefix_bytes: bytes,
    segments_tmp_path: Path,
) -> None:
    """Stream chapter JSON header + disk-staged segments array into ZIP in bounded chunks."""
    with zf.open(arcname, "w", force_zip64=True) as zout:
        zout.write(prefix_bytes)
        with segments_tmp_path.open("rb") as sin:
            while True:
                block = sin.read(ZIP_STREAM_COPY_BYTES)
                if not block:
                    break
                zout.write(block)
        zout.write(b"]}")


def _write_chapter_txt_to_zip_and_combined_sync(
    *,
    zf: zipfile.ZipFile,
    arcname: str,
    header_bytes: bytes,
    body_header_bytes: bytes,
    combined_chapter_banner_bytes: bytes,
    transcript_tmp_path: Path,
    combined_fp: Any,
) -> None:
    """Stream chapter TXT into both the ZIP entry and the disk-staged combined TXT file."""
    combined_fp.write(combined_chapter_banner_bytes)
    combined_fp.write(body_header_bytes)
    with zf.open(arcname, "w", force_zip64=True) as zout:
        zout.write(header_bytes)
        zout.write(body_header_bytes)
        with transcript_tmp_path.open("rb") as tin:
            while True:
                block = tin.read(ZIP_STREAM_COPY_BYTES)
                if not block:
                    break
                zout.write(block)
                combined_fp.write(block)
    combined_fp.write(b"\n\n")


class TaggedDatasetExporterService:
    @staticmethod
    async def get_summary(
        db: AsyncSession,
        user_id: str | None = None,
    ) -> list[TaggedProjectSummaryResponse]:
        """
        Query all projects that contain tagged chapters and return summary statistics.
        """
        # 1. Fetch projects
        proj_stmt = select(ProjectModel).options(selectinload(ProjectModel.thumbnail_attachment))
        if user_id:
            proj_stmt = proj_stmt.where(ProjectModel.user_id == user_id)
        proj_stmt = proj_stmt.order_by(ProjectModel.updated_at.desc())
        projects = list((await db.execute(proj_stmt)).scalars().all())

        if not projects:
            return []

        project_ids = [p.id for p in projects]

        # 2. Query total chapters count per project
        total_ch_stmt = (
            select(ChapterModel.project_id, func.count(ChapterModel.id))
            .where(ChapterModel.project_id.in_(project_ids))
            .group_by(ChapterModel.project_id)
        )
        total_ch_map = dict((await db.execute(total_ch_stmt)).all())

        # 3. Query tagged chapters count and word count per project
        tagged_ch_stmt = (
            select(
                ChapterModel.project_id,
                func.count(ChapterModel.id).label("tagged_count"),
                func.sum(ChapterModel.word_count).label("total_words"),
            )
            .where(
                ChapterModel.project_id.in_(project_ids),
                ChapterModel.status.in_(TAGGED_STATUSES),
            )
            .group_by(ChapterModel.project_id)
        )
        tagged_ch_rows = (await db.execute(tagged_ch_stmt)).all()
        tagged_ch_map = {r.project_id: r.tagged_count for r in tagged_ch_rows}
        tagged_words_map = {r.project_id: int(r.total_words or 0) for r in tagged_ch_rows}

        # 4. Query segment statistics for tagged chapters via SQL join (avoids giant IN-clause on 1,000+ chapters)
        seg_stats_map: dict[str, dict[str, int]] = {
            p_id: {"total": 0, "dialogue": 0} for p_id in project_ids
        }

        if any(tagged_ch_map.values()):
            seg_stmt = (
                select(
                    ChapterModel.project_id,
                    func.count(ScriptSegmentModel.id).label("total_segs"),
                    func.count(ScriptSegmentModel.id)
                    .filter(ScriptSegmentModel.is_dialogue.is_(True))
                    .label("dialogue_segs"),
                )
                .join(ChapterModel, ChapterModel.id == ScriptSegmentModel.chapter_id)
                .where(
                    ChapterModel.project_id.in_(project_ids),
                    ChapterModel.status.in_(TAGGED_STATUSES),
                )
                .group_by(ChapterModel.project_id)
            )
            for r in (await db.execute(seg_stmt)).all():
                seg_stats_map[r.project_id] = {
                    "total": int(r.total_segs or 0),
                    "dialogue": int(r.dialogue_segs or 0),
                }

        summaries: list[TaggedProjectSummaryResponse] = []
        for p in projects:
            tagged_count = tagged_ch_map.get(p.id, 0)
            if tagged_count == 0:
                continue

            cover_url = None
            if p.thumbnail_attachment:
                cover_url = AttachmentService.get_presigned_url(p.thumbnail_attachment)

            summaries.append(
                TaggedProjectSummaryResponse(
                    id=p.id,
                    title=p.title,
                    author=p.author,
                    cover_url=cover_url,
                    total_chapters=total_ch_map.get(p.id, 0),
                    tagged_chapters_count=tagged_count,
                    tagged_segments_count=seg_stats_map[p.id]["total"],
                    dialogue_segments_count=seg_stats_map[p.id]["dialogue"],
                    total_words=tagged_words_map.get(p.id, 0),
                    updated_at=p.updated_at,
                )
            )

        summaries.sort(key=lambda s: s.tagged_chapters_count, reverse=True)
        return summaries

    @staticmethod
    @asynccontextmanager
    async def _borrow_session(
        *,
        session_factory: async_sessionmaker[AsyncSession] | None,
        db: AsyncSession | None,
    ):
        """Open a short-lived DB session per batch when a factory is provided,
        so long-running exports never pin a DB connection or bloat SQLAlchemy's identity map."""
        if session_factory is not None:
            async with session_factory() as session:
                yield session
        elif db is not None:
            yield db
        else:
            factory = get_session_factory()
            async with factory() as session:
                yield session

    @staticmethod
    async def export_tagged_dataset_to_file(
        *,
        output_dir: Path,
        project_ids: list[str] | None = None,
        export_format: str = "json",
        user_id: str | None = None,
        session_factory: async_sessionmaker[AsyncSession] | None = None,
        db: AsyncSession | None = None,
        progress_callback: ProgressCallback | None = None,
        is_cancelled: CancelCheckCallback | None = None,
        chapter_page_size: int = CHAPTER_PAGE_SIZE,
        segment_chunk_size: int = SEGMENT_CHUNK_SIZE,
        throttle_enabled: bool = True,
        min_free_disk_bytes: int = MIN_FREE_DISK_BYTES,
    ) -> DatasetExportResult:
        """Stream a complete tagged dataset directly into a ZIP archive on disk.

        Designed for constant O(1) memory footprint and low VPS CPU/DB impact even on
        multi-million/billion-line datasets while synthesis/tagging jobs run concurrently:
        - Zero in-memory ZIP buffers or giant string/list accumulators.
        - Short-lived DB sessions per tiny keyset-paginated chunk with column-only projections.
        - All JSON/text formatting, file I/O, and zlib level-1 compression offloaded to worker threads.
        - Adaptive VPS load & memory back-off between chunks + disk space safety floor.
        - Serialized behind a process-wide semaphore so multiple exports never pile up.
        """
        export_format = export_format.lower().strip()
        if export_format not in {"json", "txt"}:
            export_format = "json"

        output_dir.mkdir(parents=True, exist_ok=True)
        _ensure_disk_headroom(output_dir, min_free_disk_bytes)

        async def _check_cancelled() -> None:
            if is_cancelled and await is_cancelled():
                raise ExportCancelledError("Dataset export cancelled by user")

        last_progress_ts = 0.0

        async def _report_progress(pct: float, step: str, *, force: bool = False) -> None:
            nonlocal last_progress_ts
            if not progress_callback:
                return
            now = time.monotonic()
            if not force and (now - last_progress_ts) < PROGRESS_UPDATE_INTERVAL_SEC:
                return
            last_progress_ts = now
            await progress_callback(pct, step)

        await _report_progress(
            5.0, "Waiting for export slot (VPS-safe single-stream queue)...", force=True
        )

        async with _EXPORT_SEMAPHORE:
            await _check_cancelled()

            # 1. Resolve lightweight project list + total tagged chapter count for progress tracking
            async with TaggedDatasetExporterService._borrow_session(
                session_factory=session_factory, db=db
            ) as session:
                proj_stmt = select(
                    ProjectModel.id,
                    ProjectModel.title,
                    ProjectModel.author,
                    ProjectModel.genre,
                    ProjectModel.settings,
                )
                if project_ids:
                    proj_stmt = proj_stmt.where(ProjectModel.id.in_(project_ids))
                if user_id:
                    proj_stmt = proj_stmt.where(ProjectModel.user_id == user_id)
                proj_rows = list((await session.execute(proj_stmt)).all())

                if not proj_rows:
                    raise NotFoundError("No matching projects found for dataset export")

                resolved_proj_ids = [r.id for r in proj_rows]
                ch_counts_stmt = (
                    select(ChapterModel.project_id, func.count(ChapterModel.id))
                    .where(
                        ChapterModel.project_id.in_(resolved_proj_ids),
                        ChapterModel.status.in_(TAGGED_STATUSES),
                    )
                    .group_by(ChapterModel.project_id)
                )
                ch_count_by_project = {
                    pid: int(cnt) for pid, cnt in (await session.execute(ch_counts_stmt)).all()
                }

            total_target_chapters = sum(ch_count_by_project.values())
            now_str = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
            archive_name = f"novelova_tagged_dataset_{export_format}_{now_str}.zip"
            final_archive_path = output_dir / archive_name

            work_dir = Path(tempfile.mkdtemp(prefix="novelova_ds_export_", dir=str(output_dir)))
            tmp_zip_path = work_dir / f".{archive_name}.part"
            combined_filename = (
                "fine_tuning_train.jsonl" if export_format == "json" else "all_tagged_dataset.txt"
            )
            combined_path = work_dir / combined_filename

            total_exported_chapters = 0
            total_exported_segments = 0
            total_exported_dialogues = 0
            fine_tuning_samples_count = 0
            projects_meta: list[dict[str, Any]] = []

            zf: zipfile.ZipFile | None = None
            combined_fp: Any = None

            try:
                zf = await asyncio.to_thread(
                    zipfile.ZipFile,
                    tmp_zip_path,
                    "w",
                    zipfile.ZIP_DEFLATED,
                    True,
                    ZIP_COMPRESS_LEVEL,
                )

                if export_format == "json":
                    combined_fp = combined_path.open("w", encoding="utf-8", buffering=64 * 1024)
                else:
                    combined_fp = combined_path.open("wb", buffering=64 * 1024)
                    header_banner = (
                        "\n".join(
                            [
                                "=" * 80,
                                "NOVELOVA MASTER TAGGED DATASET",
                                f"Exported At: {datetime.now(UTC).isoformat()}",
                                f"Total Projects Included: {len(proj_rows)}",
                                "=" * 80,
                                "",
                            ]
                        )
                        + "\n"
                    )
                    await asyncio.to_thread(combined_fp.write, header_banner.encode("utf-8"))

                await _report_progress(
                    8.0,
                    f"Streaming {total_target_chapters:,} tagged chapter(s) across {len(proj_rows)} project(s)...",
                    force=True,
                )

                for proj in proj_rows:
                    await _check_cancelled()
                    tagged_ch_count = ch_count_by_project.get(proj.id, 0)
                    if tagged_ch_count == 0:
                        continue

                    p_slug = slugify(proj.title)

                    # Load lightweight character roster for this project only
                    async with TaggedDatasetExporterService._borrow_session(
                        session_factory=session_factory, db=db
                    ) as session:
                        char_rows = (
                            await session.execute(
                                select(
                                    CharacterModel.name,
                                    CharacterModel.gender,
                                    CharacterModel.role_description,
                                    CharacterModel.is_general,
                                    CharacterModel.aliases,
                                    CharacterModel.dialogue_count,
                                    CharacterModel.assigned_voice_name,
                                )
                                .where(CharacterModel.project_id == proj.id)
                                .order_by(CharacterModel.dialogue_count.desc())
                            )
                        ).all()

                        char_roster = [
                            {
                                "name": c.name,
                                "gender": c.gender,
                                "role": c.role_description
                                or ("Protagonist" if c.is_general else "Character"),
                                "aliases": c.aliases or [],
                                "dialogue_count": c.dialogue_count,
                                "assigned_voice": c.assigned_voice_name,
                            }
                            for c in char_rows
                        ]
                        char_gender_map = {c["name"]: c["gender"] for c in char_roster}
                        char_roster_top30 = char_roster[:30]

                        proj_settings = proj.settings or {}
                        if proj_settings.get("narrative_pov"):
                            narrative_pov = proj_settings["narrative_pov"]
                        elif proj_settings.get("pov_mode"):
                            narrative_pov = {
                                "mode": proj_settings.get("pov_mode"),
                                "protagonist": proj_settings.get("pov_protagonist"),
                            }
                        else:
                            sample_ch_ids = list(
                                (
                                    await session.execute(
                                        select(ChapterModel.id)
                                        .where(
                                            ChapterModel.project_id == proj.id,
                                            ChapterModel.status.in_(TAGGED_STATUSES),
                                        )
                                        .order_by(
                                            ChapterModel.order_index, ChapterModel.chapter_number
                                        )
                                        .limit(2)
                                    )
                                )
                                .scalars()
                                .all()
                            )
                            sample_texts: list[str] = []
                            if sample_ch_ids:
                                sample_texts = [
                                    t
                                    for t in (
                                        await session.execute(
                                            select(ScriptSegmentModel.text)
                                            .where(ScriptSegmentModel.chapter_id.in_(sample_ch_ids))
                                            .order_by(ScriptSegmentModel.order_index.asc())
                                            .limit(10)
                                        )
                                    )
                                    .scalars()
                                    .all()
                                    if t
                                ]
                            narrative_pov = {
                                "mode": "first_person"
                                if any("I " in t for t in sample_texts)
                                else "third_person",
                                "protagonist": next(
                                    (c["name"] for c in char_roster if c["dialogue_count"] > 100),
                                    None,
                                ),
                            }

                    proj_info = {
                        "id": proj.id,
                        "title": proj.title,
                        "author": proj.author,
                        "genre": proj.genre,
                        "narrative_pov": narrative_pov,
                        "total_tagged_chapters": tagged_ch_count,
                        "total_characters": len(char_roster),
                    }
                    projects_meta.append(proj_info)

                    # Write project character roster into ZIP (off the event loop)
                    if export_format == "json":
                        roster_payload = json.dumps(
                            {
                                "project_id": proj.id,
                                "project_title": proj.title,
                                "narrative_pov": narrative_pov,
                                "characters": char_roster,
                            },
                            indent=2,
                            ensure_ascii=False,
                        )
                        await asyncio.to_thread(
                            zf.writestr, f"{p_slug}/character_roster.json", roster_payload
                        )
                    else:
                        char_txt = [
                            "=" * 80,
                            f"CHARACTER ROSTER & DOSSIER: {proj.title}",
                            f"Narrative POV: {narrative_pov.get('mode', 'unknown')} | Protagonist: {narrative_pov.get('protagonist', 'N/A')}",
                            "=" * 80,
                            "",
                        ]
                        for c in char_roster:
                            aliases_str = (
                                f" [Aliases: {', '.join(c['aliases'])}]" if c["aliases"] else ""
                            )
                            char_txt.append(
                                f"- {c['name']} ({c['gender']}) - {c['role']}{aliases_str}"
                            )
                        await asyncio.to_thread(
                            zf.writestr, f"{p_slug}/character_roster.txt", "\n".join(char_txt)
                        )

                    # Stream chapters in tiny keyset-paginated pages (no giant IN clauses or full-table loads)
                    last_ch_cursor: tuple[int, int, str] | None = None
                    while True:
                        await _check_cancelled()
                        async with TaggedDatasetExporterService._borrow_session(
                            session_factory=session_factory, db=db
                        ) as session:
                            ch_stmt = select(
                                ChapterModel.id,
                                ChapterModel.chapter_number,
                                ChapterModel.title,
                                ChapterModel.word_count,
                                ChapterModel.order_index,
                            ).where(
                                ChapterModel.project_id == proj.id,
                                ChapterModel.status.in_(TAGGED_STATUSES),
                            )
                            if last_ch_cursor is not None:
                                c_order, c_num, c_id = last_ch_cursor
                                ch_stmt = ch_stmt.where(
                                    or_(
                                        ChapterModel.order_index > c_order,
                                        and_(
                                            ChapterModel.order_index == c_order,
                                            ChapterModel.chapter_number > c_num,
                                        ),
                                        and_(
                                            ChapterModel.order_index == c_order,
                                            ChapterModel.chapter_number == c_num,
                                            ChapterModel.id > c_id,
                                        ),
                                    )
                                )
                            ch_stmt = ch_stmt.order_by(
                                ChapterModel.order_index.asc(),
                                ChapterModel.chapter_number.asc(),
                                ChapterModel.id.asc(),
                            ).limit(chapter_page_size)
                            ch_page = [
                                _ChapterHeader(
                                    id=r.id,
                                    chapter_number=r.chapter_number,
                                    title=r.title,
                                    word_count=r.word_count,
                                    order_index=r.order_index,
                                )
                                for r in (await session.execute(ch_stmt)).all()
                            ]

                        if not ch_page:
                            break
                        last_ch = ch_page[-1]
                        last_ch_cursor = (last_ch.order_index, last_ch.chapter_number, last_ch.id)

                        for ch in ch_page:
                            await _check_cancelled()
                            _ensure_disk_headroom(work_dir, min_free_disk_bytes)

                            ch_slug = slugify(ch.title)
                            ch_filename = f"ch_{ch.chapter_number:03d}_{ch_slug}"
                            ch_tmp_path = work_dir / f"ch_{ch.id}.tmp"

                            ch_seg_count = 0
                            ch_dialogue_count = 0
                            names_in_ch: set[str] = set()

                            # Sliding window state for JSONL (O(25) constant memory)
                            window_size = 25
                            window_step = 20
                            window_buf: list[_SegmentRow] = []
                            window_idx = 0

                            try:
                                with ch_tmp_path.open(
                                    "w", encoding="utf-8", buffering=64 * 1024
                                ) as ch_fp:
                                    last_seg_cursor: tuple[int, str] | None = None
                                    first_seg_written = False

                                    while True:
                                        await _check_cancelled()
                                        async with TaggedDatasetExporterService._borrow_session(
                                            session_factory=session_factory, db=db
                                        ) as session:
                                            seg_stmt = select(
                                                ScriptSegmentModel.id,
                                                ScriptSegmentModel.order_index,
                                                ScriptSegmentModel.text,
                                                ScriptSegmentModel.delivery_type,
                                                ScriptSegmentModel.continuation_type,
                                                ScriptSegmentModel.speaker,
                                                ScriptSegmentModel.speaker_gender,
                                                ScriptSegmentModel.emotion,
                                                ScriptSegmentModel.is_dialogue,
                                                ScriptSegmentModel.is_internal_thought,
                                                ScriptSegmentModel.raw_speaker_tag,
                                                ScriptSegmentModel.dialogue_chain_id,
                                            ).where(ScriptSegmentModel.chapter_id == ch.id)

                                            if last_seg_cursor is not None:
                                                s_order, s_id = last_seg_cursor
                                                seg_stmt = seg_stmt.where(
                                                    or_(
                                                        ScriptSegmentModel.order_index > s_order,
                                                        and_(
                                                            ScriptSegmentModel.order_index
                                                            == s_order,
                                                            ScriptSegmentModel.id > s_id,
                                                        ),
                                                    )
                                                )

                                            seg_stmt = seg_stmt.order_by(
                                                ScriptSegmentModel.order_index.asc(),
                                                ScriptSegmentModel.id.asc(),
                                            ).limit(segment_chunk_size)

                                            seg_chunk = [
                                                _SegmentRow(
                                                    id=r.id,
                                                    order_index=r.order_index,
                                                    text=r.text,
                                                    delivery_type=r.delivery_type,
                                                    continuation_type=r.continuation_type,
                                                    speaker=r.speaker,
                                                    speaker_gender=r.speaker_gender,
                                                    emotion=r.emotion,
                                                    is_dialogue=bool(r.is_dialogue),
                                                    is_internal_thought=bool(r.is_internal_thought),
                                                    raw_speaker_tag=r.raw_speaker_tag,
                                                    dialogue_chain_id=r.dialogue_chain_id,
                                                )
                                                for r in (await session.execute(seg_stmt)).all()
                                            ]

                                        if not seg_chunk:
                                            break

                                        last_s = seg_chunk[-1]
                                        last_seg_cursor = (last_s.order_index, last_s.id)

                                        # Format and flush this 500-segment chunk in a worker thread
                                        def _process_chunk_sync(
                                            chunk: list[_SegmentRow] = seg_chunk,
                                        ) -> tuple[int, int, list[str], int]:
                                            nonlocal first_seg_written, window_idx
                                            c_segs = 0
                                            c_dial = 0
                                            c_names: list[str] = []
                                            c_samples = 0

                                            if export_format == "json":
                                                out_parts: list[str] = []
                                                jsonl_parts: list[str] = []
                                                for s in chunk:
                                                    c_segs += 1
                                                    if s.is_dialogue:
                                                        c_dial += 1
                                                    if (
                                                        s.speaker
                                                        and s.speaker != "Narrator"
                                                        and s.speaker != "System / Interface"
                                                    ):
                                                        c_names.append(s.speaker)

                                                    if first_seg_written:
                                                        out_parts.append(",")
                                                    else:
                                                        first_seg_written = True
                                                    out_parts.append(_format_segment_json(s))

                                                    window_buf.append(s)
                                                    if len(window_buf) >= window_size:
                                                        line = _format_sliding_window_jsonl(
                                                            p_slug=p_slug,
                                                            project_title=proj.title,
                                                            narrative_pov=narrative_pov,
                                                            char_roster_top30=char_roster_top30,
                                                            chapter_number=ch.chapter_number,
                                                            window_idx=window_idx,
                                                            window=window_buf[:window_size],
                                                        )
                                                        window_idx += 1
                                                        del window_buf[:window_step]
                                                        if line is not None:
                                                            jsonl_parts.append(line + "\n")
                                                            c_samples += 1

                                                if out_parts:
                                                    ch_fp.write("".join(out_parts))
                                                if jsonl_parts:
                                                    combined_fp.write("".join(jsonl_parts))
                                            else:
                                                txt_parts: list[str] = []
                                                for s in chunk:
                                                    c_segs += 1
                                                    if s.is_dialogue:
                                                        c_dial += 1
                                                    if (
                                                        s.speaker
                                                        and s.speaker != "Narrator"
                                                        and s.speaker != "System / Interface"
                                                    ):
                                                        c_names.append(s.speaker)
                                                    txt_parts.append(_format_segment_txt_lines(s))
                                                if txt_parts:
                                                    ch_fp.write("".join(txt_parts))

                                            return c_segs, c_dial, c_names, c_samples

                                        c_segs, c_dial, c_names, c_samples = (
                                            await asyncio.to_thread(_process_chunk_sync)
                                        )
                                        ch_seg_count += c_segs
                                        ch_dialogue_count += c_dial
                                        names_in_ch.update(c_names)
                                        fine_tuning_samples_count += c_samples

                                        # Adaptive yield after every segment chunk so VPS never spikes
                                        await _pace_for_vps_health(
                                            throttle_enabled=throttle_enabled
                                        )

                                    # Flush trailing sliding windows for JSONL after chapter ends
                                    if export_format == "json" and window_buf:

                                        def _drain_trailing_windows_sync() -> int:
                                            nonlocal window_idx
                                            emitted = 0
                                            jsonl_parts: list[str] = []
                                            while window_buf:
                                                line = _format_sliding_window_jsonl(
                                                    p_slug=p_slug,
                                                    project_title=proj.title,
                                                    narrative_pov=narrative_pov,
                                                    char_roster_top30=char_roster_top30,
                                                    chapter_number=ch.chapter_number,
                                                    window_idx=window_idx,
                                                    window=window_buf[:window_size],
                                                )
                                                window_idx += 1
                                                if line is not None:
                                                    jsonl_parts.append(line + "\n")
                                                    emitted += 1
                                                if len(window_buf) <= window_step:
                                                    window_buf.clear()
                                                    break
                                                del window_buf[:window_step]
                                            if jsonl_parts:
                                                combined_fp.write("".join(jsonl_parts))
                                            return emitted

                                        fine_tuning_samples_count += await asyncio.to_thread(
                                            _drain_trailing_windows_sync
                                        )

                                # Stream finished chapter temp file into the ZIP archive
                                if export_format == "json":
                                    ch_prefix_obj = {
                                        "dataset_version": "1.0",
                                        "project": {
                                            "id": proj.id,
                                            "title": proj.title,
                                            "author": proj.author,
                                            "narrative_pov": narrative_pov,
                                        },
                                        "chapter": {
                                            "id": ch.id,
                                            "chapter_number": ch.chapter_number,
                                            "title": ch.title,
                                            "word_count": ch.word_count,
                                            "total_segments": ch_seg_count,
                                            "dialogue_count": ch_dialogue_count,
                                        },
                                        "character_bible": char_roster,
                                        "characters_present_in_chapter": sorted(names_in_ch),
                                    }
                                    # Trim trailing '}' and append ',"segments":[' to stream segments directly
                                    prefix_str = (
                                        json.dumps(
                                            ch_prefix_obj,
                                            ensure_ascii=False,
                                            separators=(",", ":"),
                                        )[:-1]
                                        + ',"segments":['
                                    )
                                    await asyncio.to_thread(
                                        _write_chapter_json_to_zip_sync,
                                        zf=zf,
                                        arcname=f"{p_slug}/chapters/{ch_filename}.json",
                                        prefix_bytes=prefix_str.encode("utf-8"),
                                        segments_tmp_path=ch_tmp_path,
                                    )
                                else:
                                    header_lines = [
                                        "=" * 80,
                                        f"NOVEL: {proj.title}",
                                        f"CHAPTER: {ch.chapter_number} - {ch.title}",
                                        f"WORDS: {ch.word_count:,} | SEGMENTS: {ch_seg_count} | DIALOGUES: {ch_dialogue_count}",
                                        f"POV: {narrative_pov.get('mode', 'N/A')} (Protagonist: {narrative_pov.get('protagonist', 'N/A')})",
                                        "=" * 80,
                                        "",
                                    ]
                                    body_header_lines = ["[CHARACTERS PRESENT IN CHAPTER]"]
                                    if names_in_ch:
                                        for name in sorted(names_in_ch):
                                            gnd = char_gender_map.get(name, "unknown")
                                            body_header_lines.append(f"- {name} ({gnd})")
                                    else:
                                        body_header_lines.append(
                                            "- (No attributed character dialogue)"
                                        )
                                    body_header_lines.extend(
                                        ["", "=" * 80, "[ANNOTATED TRANSCRIPT]", "=" * 80, ""]
                                    )
                                    combined_banner = (
                                        "\n".join(
                                            [
                                                "#" * 80,
                                                f"# BOOK: {proj.title}",
                                                f"## CHAPTER {ch.chapter_number}: {ch.title}",
                                                "#" * 80,
                                                "",
                                            ]
                                        )
                                        + "\n"
                                    )
                                    await asyncio.to_thread(
                                        _write_chapter_txt_to_zip_and_combined_sync,
                                        zf=zf,
                                        arcname=f"{p_slug}/chapters/{ch_filename}.txt",
                                        header_bytes=("\n".join(header_lines) + "\n").encode(
                                            "utf-8"
                                        ),
                                        body_header_bytes=(
                                            "\n".join(body_header_lines) + "\n"
                                        ).encode("utf-8"),
                                        combined_chapter_banner_bytes=combined_banner.encode(
                                            "utf-8"
                                        ),
                                        transcript_tmp_path=ch_tmp_path,
                                        combined_fp=combined_fp,
                                    )
                            finally:
                                ch_tmp_path.unlink(missing_ok=True)

                            total_exported_chapters += 1
                            total_exported_segments += ch_seg_count
                            total_exported_dialogues += ch_dialogue_count

                            pct = (
                                8.0
                                + (80.0 * total_exported_chapters / max(1, total_target_chapters))
                            )
                            await _report_progress(
                                pct,
                                (
                                    f"Exported {total_exported_chapters:,} / {total_target_chapters:,} chapters "
                                    f"({total_exported_segments:,} lines)..."
                                ),
                            )

                # Close combined staging file before streaming it into the ZIP
                await asyncio.to_thread(combined_fp.flush)
                await asyncio.to_thread(combined_fp.close)
                combined_fp = None

                await _check_cancelled()
                await _report_progress(
                    90.0,
                    f"Writing manifest and streaming {combined_filename} into archive...",
                    force=True,
                )

                if export_format == "json":
                    manifest = {
                        "dataset_title": "Novelova Tagged Dialogue Dataset",
                        "exported_at": datetime.now(UTC).isoformat(),
                        "format": "json",
                        "total_projects": len(projects_meta),
                        "total_chapters": total_exported_chapters,
                        "total_segments": total_exported_segments,
                        "total_dialogue_lines": total_exported_dialogues,
                        "projects": projects_meta,
                        "fine_tuning_samples_count": fine_tuning_samples_count,
                        "fine_tuning_format": "Chat/Instruction JSON Lines (OpenAI / HuggingFace compatible)",
                    }
                    await asyncio.to_thread(
                        zf.writestr,
                        "dataset_manifest.json",
                        json.dumps(manifest, indent=2, ensure_ascii=False),
                    )
                else:
                    manifest_txt = [
                        "=" * 80,
                        "NOVELOVA TAGGED DIALOGUE DATASET MANIFEST",
                        "=" * 80,
                        f"Exported At: {datetime.now(UTC).isoformat()}",
                        "Format: Plain Text Annotated Script (.txt)",
                        f"Total Projects: {len(projects_meta)}",
                        f"Total Chapters: {total_exported_chapters}",
                        f"Total Segments: {total_exported_segments:,}",
                        f"Total Dialogue Turns: {total_exported_dialogues:,}",
                        "",
                        "PROJECTS INCLUDED:",
                    ]
                    for p in projects_meta:
                        manifest_txt.append(
                            f" - {p['title']} ({p['total_tagged_chapters']} tagged chs, {p['total_characters']} characters)"
                        )
                    await asyncio.to_thread(
                        zf.writestr, "dataset_manifest.txt", "\n".join(manifest_txt)
                    )

                # Stream the combined file into the ZIP in bounded chunks with VPS-health pacing
                should_add_combined = (
                    (export_format == "json" and fine_tuning_samples_count > 0)
                    or export_format == "txt"
                )
                if should_add_combined and combined_path.exists():
                    combined_size = max(1, combined_path.stat().st_size)
                    copied_bytes = 0
                    since_yield = 0

                    def _open_zip_entry():
                        return zf.open(combined_filename, "w", force_zip64=True)

                    zout = await asyncio.to_thread(_open_zip_entry)
                    try:
                        with combined_path.open("rb") as cin:
                            while True:
                                await _check_cancelled()

                                def _copy_slice() -> int:
                                    data = cin.read(ZIP_STREAM_COPY_BYTES)
                                    if not data:
                                        return 0
                                    zout.write(data)
                                    return len(data)

                                n = await asyncio.to_thread(_copy_slice)
                                if n == 0:
                                    break
                                copied_bytes += n
                                since_yield += n
                                if since_yield >= ZIP_COPY_YIELD_EVERY_BYTES:
                                    since_yield = 0
                                    _ensure_disk_headroom(work_dir, min_free_disk_bytes)
                                    await _pace_for_vps_health(throttle_enabled=throttle_enabled)
                                    pct = 90.0 + (8.0 * copied_bytes / combined_size)
                                    await _report_progress(
                                        pct,
                                        f"Compressing {combined_filename} ({copied_bytes // (1024 * 1024):,} MB / {combined_size // (1024 * 1024):,} MB)...",
                                    )
                    finally:
                        await asyncio.to_thread(zout.close)

                # Remove combined staging file immediately to reclaim disk space before finalizing
                combined_path.unlink(missing_ok=True)

                await asyncio.to_thread(zf.close)
                zf = None

                os.replace(tmp_zip_path, final_archive_path)
                final_size = final_archive_path.stat().st_size

                logger.info(
                    "Exported tagged dataset (%s) to %s: %d projects, %d chapters, %d segments, %d dialogues (%d bytes)",
                    export_format,
                    final_archive_path.name,
                    len(projects_meta),
                    total_exported_chapters,
                    total_exported_segments,
                    total_exported_dialogues,
                    final_size,
                )

                return DatasetExportResult(
                    archive_path=final_archive_path,
                    archive_name=archive_name,
                    size_bytes=final_size,
                    total_projects=len(projects_meta),
                    total_chapters=total_exported_chapters,
                    total_segments=total_exported_segments,
                    total_dialogues=total_exported_dialogues,
                    fine_tuning_samples=fine_tuning_samples_count,
                )
            except BaseException:
                if combined_fp is not None:
                    try:
                        combined_fp.close()
                    except Exception:
                        pass
                if zf is not None:
                    try:
                        zf.close()
                    except Exception:
                        pass
                final_archive_path.unlink(missing_ok=True)
                raise
            finally:
                shutil.rmtree(work_dir, ignore_errors=True)

    @staticmethod
    async def export_tagged_dataset(
        db: AsyncSession,
        project_ids: list[str] | None = None,
        export_format: str = "json",
        user_id: str | None = None,
    ) -> tuple[io.BytesIO, str]:
        """Legacy helper returning BytesIO; prefer export_tagged_dataset_to_file() for production."""
        with tempfile.TemporaryDirectory(prefix="novelova_ds_legacy_") as tmp_dir:
            res = await TaggedDatasetExporterService.export_tagged_dataset_to_file(
                output_dir=Path(tmp_dir),
                project_ids=project_ids,
                export_format=export_format,
                user_id=user_id,
                db=db,
            )
            buf = io.BytesIO(res.archive_path.read_bytes())
            buf.seek(0)
            return buf, res.archive_name
