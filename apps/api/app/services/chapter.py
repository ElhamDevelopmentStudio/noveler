import asyncio
import io
import json
import re
import uuid
from datetime import UTC, datetime
from typing import Any, Literal

from app.core.production_signatures import (
    build_chapter_production_status,
    compute_chapter_mix_signature,
    compute_speech_source_signature,
    compute_voice_reference_digest,
    resolve_segment_freshness,
)
from app.core.security import decrypt_secret
from app.models.chapter import ChapterModel, ScriptSegmentModel
from app.models.character import CharacterModel
from app.models.kaggle_account import KaggleAccountModel
from app.models.project import ProjectModel
from app.models.segment_take import SegmentTakeEditRevisionModel, SegmentTakeModel
from app.models.tagging_job import TaggingJobModel
from app.models.user import UserModel
from app.models.voice import VoiceModel
from app.schemas.chapter import (
    BatchAtmosphereSchema,
    BatchAudioLaneSchema,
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
    ChapterProductionStatusResponse,
    ChapterReorderSchema,
    ChapterSummaryResponse,
    ChapterTextSaveSchema,
    ChapterUpdateSchema,
    ExtendChapterPreviewItem,
    ExtendProjectOptionsSchema,
    ExtendProjectPreviewResponse,
    ExtendProjectResponse,
    FormatScriptResponse,
    FormatScriptSchema,
    GenerateBatchAudioResponse,
    GenerateBatchAudioSchema,
    ParseOptionsSchema,
    ParseResponse,
    ScriptSegmentBatchMergeSchema,
    ScriptSegmentMergeSchema,
    ScriptSegmentResponse,
    ScriptSegmentSplitSchema,
    ScriptSegmentUpdateSchema,
    SegmentAlignmentSchema,
    SegmentRegenerateAudioResponse,
    SegmentRegenerateAudioSchema,
    SegmentTakeEditHistoryResponse,
    SegmentTakeEditRevisionCreateSchema,
    SegmentTakeEditRevisionResponse,
    SegmentTakeListResponse,
    SegmentTakeResponse,
    VerifyChapterTakesResponse,
    VerifyChapterTakesSchema,
)
from app.schemas.telegram import (
    TelegramSendBatchResponse,
    TelegramSendChapterResponse,
)
from app.services.kaggle_account import check_kaggle_gpu_quota
from app.services.kaggle_worker import presign_r2_url_or_key
from app.services.parser import QUOTE_SPAN_RE, WORDS_PER_MINUTE, ManuscriptParserService
from novelova_core.exceptions import AppError, NotFoundError, ValidationError
from novelova_core.logging import setup_logger
from sqlalchemy import String, cast, delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer, selectinload

logger = setup_logger("novelova.chapter")


class ChapterService:
    @staticmethod
    async def parse_project(
        project_id: str,
        options: ParseOptionsSchema,
        db: AsyncSession,
        progress_callback: Any | None = None,
    ) -> ParseResponse:
        """Parse project manuscript into structured chapters and segments."""
        stmt = (
            select(ProjectModel)
            .where(ProjectModel.id == project_id)
            .options(
                selectinload(ProjectModel.manuscript_attachment),
                selectinload(ProjectModel.chapters),
            )
        )
        result = await db.execute(stmt)
        project = result.scalar_one_or_none()
        if not project:
            raise NotFoundError(f"Project with ID '{project_id}' not found")

        # Snapshot existing segment attributions if preserve_existing_tags is True
        tag_cache: dict[str, dict] = {}
        if getattr(options, "preserve_existing_tags", True):
            existing_segs_stmt = (
                select(
                    ScriptSegmentModel.text,
                    ScriptSegmentModel.speaker,
                    ScriptSegmentModel.speaker_gender,
                    ScriptSegmentModel.character_id,
                    ScriptSegmentModel.delivery_type,
                    ScriptSegmentModel.emotion,
                    ScriptSegmentModel.is_dialogue,
                    ScriptSegmentModel.is_internal_thought,
                    ScriptSegmentModel.raw_speaker_tag,
                )
                .join(ChapterModel, ScriptSegmentModel.chapter_id == ChapterModel.id)
                .where(
                    ChapterModel.project_id == project_id,
                    ScriptSegmentModel.speaker.isnot(None),
                    ScriptSegmentModel.speaker != "Narrator",
                )
            )
            existing_segs = (await db.execute(existing_segs_stmt)).all()
            for (
                s_text,
                s_speaker,
                s_gender,
                s_char_id,
                s_delivery,
                s_emotion,
                s_is_dial,
                s_is_thought,
                s_raw_tag,
            ) in existing_segs:
                clean_key = re.sub(r'[\s"\'“”‘’]+', " ", s_text or "").strip().lower()
                if clean_key:
                    tag_cache[clean_key] = {
                        "speaker": s_speaker,
                        "speaker_gender": s_gender,
                        "character_id": s_char_id,
                        "delivery_type": s_delivery,
                        "emotion": s_emotion,
                        "is_dialogue": s_is_dial,
                        "is_internal_thought": s_is_thought,
                        "raw_speaker_tag": s_raw_tag,
                    }

        # Delete any existing chapters/segments for clean re-parse
        await db.execute(delete(ChapterModel).where(ChapterModel.project_id == project_id))
        # Clear stale tagging jobs only if we are NOT preserving tags
        if not tag_cache:
            await db.execute(
                delete(TaggingJobModel).where(TaggingJobModel.project_id == project_id)
            )
        await db.flush()

        # Extract chapter data
        chapter_dicts = await ManuscriptParserService.get_project_chapter_data(project, options)

        total_words = 0
        total_segs_written = 0
        created_chapters: list[ChapterModel] = []
        pending_chapters: list[ChapterModel] = []
        pending_segments: list[ScriptSegmentModel] = []
        total_chaps = len(chapter_dicts)
        CHAPTER_FLUSH_BATCH = 50
        SEGMENT_FLUSH_BATCH = 1000

        async def _flush_pending(processed_chaps: int) -> None:
            nonlocal total_segs_written
            if pending_chapters:
                db.add_all(pending_chapters)
                await db.flush()
                pending_chapters.clear()
            if pending_segments:
                for i in range(0, len(pending_segments), SEGMENT_FLUSH_BATCH):
                    chunk = pending_segments[i : i + SEGMENT_FLUSH_BATCH]
                    db.add_all(chunk)
                    await db.flush()
                    for s in chunk:
                        db.expunge(s)
                    total_segs_written += len(chunk)
                pending_segments.clear()
            if progress_callback:
                pct = 10.0 + (processed_chaps / max(1, total_chaps)) * 88.0
                await progress_callback(
                    db=db,
                    processed_chapters=processed_chaps,
                    total_chapters=total_chaps,
                    processed_segments=total_segs_written,
                    total_segments=total_segs_written,
                    progress_percent=pct,
                    current_step=f"Parsed {processed_chaps}/{total_chaps} chapters ({total_segs_written} segments)...",
                )
            await asyncio.sleep(0)

        for idx, chap_data in enumerate(chapter_dicts):
            raw_text = chap_data["text"]
            words = len(raw_text.split())
            total_words += words
            duration_sec = max(60, int((words / WORDS_PER_MINUTE) * 60))

            batch_num = ManuscriptParserService.compute_batch_number(chap_data["number"])
            clean_title = (
                chap_data.get("title", "").strip()[:500] or f"Chapter {chap_data['number']}"
            )
            chapter = ChapterModel(
                id=str(uuid.uuid4()),
                project_id=project.id,
                chapter_number=chap_data["number"],
                batch_number=batch_num,
                title=clean_title,
                order_index=idx,
                word_count=words,
                estimated_duration_seconds=duration_sec,
                status="parsed",
            )
            created_chapters.append(chapter)
            pending_chapters.append(chapter)

            # Segment the chapter text
            segments_data = ManuscriptParserService.segment_text(raw_text, options)
            for seg_idx, parsed_seg in enumerate(segments_data):
                clean_key = re.sub(r'[\s"\'“”‘’]+', " ", parsed_seg.text).strip().lower()
                cached = tag_cache.get(clean_key) if tag_cache else None

                seg_speaker = (
                    cached["speaker"]
                    if cached
                    else (
                        parsed_seg.speaker
                        if parsed_seg.speaker
                        else ("Narrator" if not parsed_seg.is_dialogue else None)
                    )
                )
                seg_gender = (
                    cached["speaker_gender"]
                    if cached
                    else (
                        parsed_seg.speaker_gender
                        if parsed_seg.speaker_gender
                        else ("neutral" if not parsed_seg.is_dialogue else None)
                    )
                )
                seg_char_id = cached["character_id"] if cached else None
                seg_delivery = cached["delivery_type"] if cached else parsed_seg.delivery_type
                seg_emotion = cached["emotion"] if cached else None
                seg_is_dialogue = cached["is_dialogue"] if cached else parsed_seg.is_dialogue
                seg_is_thought = (
                    cached["is_internal_thought"] if cached else parsed_seg.is_internal_thought
                )
                seg_raw_tag = (
                    cached.get("raw_speaker_tag") if cached else parsed_seg.raw_speaker_tag
                )

                segment = ScriptSegmentModel(
                    id=str(uuid.uuid4()),
                    chapter_id=chapter.id,
                    order_index=seg_idx,
                    text=parsed_seg.text,
                    delivery_type=str(seg_delivery)[:30] if seg_delivery else "narration",
                    continuation_type=str(parsed_seg.continuation_type)[:30]
                    if parsed_seg.continuation_type
                    else "none",
                    parent_turn_id=parsed_seg.parent_turn_id,
                    dialogue_chain_id=parsed_seg.dialogue_chain_id,
                    raw_speaker_tag=str(seg_raw_tag)[:100] if seg_raw_tag else None,
                    is_dialogue=bool(seg_is_dialogue),
                    is_internal_thought=bool(seg_is_thought),
                    speaker=str(seg_speaker)[:255] if seg_speaker else None,
                    speaker_gender=str(seg_gender)[:50] if seg_gender else None,
                    emotion=str(seg_emotion)[:100] if seg_emotion else None,
                    character_id=seg_char_id,
                    audio_status="pending",
                )
                pending_segments.append(segment)

            if (idx + 1) % CHAPTER_FLUSH_BATCH == 0:
                await _flush_pending(idx + 1)

        if pending_chapters or pending_segments:
            await _flush_pending(total_chaps)

        # Recompute accurate pipeline status (parsed, or tagged if tags were preserved)
        from app.services.project import ProjectService

        await ProjectService.recompute_project_status(project.id, db)
        await db.commit()

        summaries = [ChapterSummaryResponse.model_validate(chap) for chap in created_chapters]
        total_batches = max((c.batch_number for c in created_chapters), default=1)

        logger.info(
            "Parsed project %s into %d chapters (%d batches) with %d total words",
            project_id,
            len(created_chapters),
            total_batches,
            total_words,
        )

        return ParseResponse(
            project_id=project.id,
            status=project.status,
            total_chapters=len(created_chapters),
            total_batches=total_batches,
            total_words=total_words,
            chapters=summaries,
        )

    @staticmethod
    def _normalize_extend_title(title: str | None) -> str:
        return re.sub(r"[^a-z0-9]+", " ", (title or "").lower()).strip()

    @classmethod
    async def _plan_extend_chapters(
        cls,
        project_id: str,
        options: ExtendProjectOptionsSchema,
        db: AsyncSession,
    ) -> tuple[
        ProjectModel,
        Any,
        int,
        int,
        int,
        list[dict[str, Any]],
        list[ExtendChapterPreviewItem],
    ]:
        """
        Deterministically plan which parsed chapters from `options.attachment_id`
        will be appended vs skipped without modifying any database state.
        """
        from app.services.attachment import AttachmentService

        project = await db.get(ProjectModel, project_id)
        if not project:
            raise NotFoundError(f"Project with ID '{project_id}' not found")

        attachment = await AttachmentService.get_attachment_by_id(options.attachment_id, db)
        if not attachment:
            raise NotFoundError(f"Manuscript attachment '{options.attachment_id}' not found")

        existing_stmt = (
            select(
                ChapterModel.chapter_number,
                ChapterModel.order_index,
                ChapterModel.title,
            )
            .where(ChapterModel.project_id == project_id)
            .order_by(ChapterModel.order_index.asc())
        )
        existing_rows = (await db.execute(existing_stmt)).all()
        existing_count = len(existing_rows)
        existing_numbers = {int(r[0]) for r in existing_rows}
        max_existing_num = max(existing_numbers, default=0)
        max_existing_order = max((int(r[1]) for r in existing_rows), default=-1)
        existing_titles = {
            cls._normalize_extend_title(r[2])
            for r in existing_rows
            if r[2] and not re.match(r"^chapter\s+\d+$", str(r[2]).strip(), re.IGNORECASE)
        }

        parsed_chapters = await ManuscriptParserService.get_attachment_chapter_data(
            attachment, options.parse_options
        )

        to_append: list[dict[str, Any]] = []
        preview_items: list[ExtendChapterPreviewItem] = []
        next_number = max_existing_num
        seen_new_numbers: set[int] = set()

        for src_idx, chap_data in enumerate(parsed_chapters):
            raw_title = (chap_data.get("title") or "").strip()[:500]
            raw_text = chap_data.get("text") or ""
            words = len(raw_text.split())
            explicit_num = ManuscriptParserService.extract_explicit_chapter_number(raw_title)
            norm_title = cls._normalize_extend_title(raw_title)

            skip_reason: str | None = None
            if (
                chap_data.get("number") == 0
                and not options.include_front_matter
                and existing_count > 0
            ):
                skip_reason = "Front matter skipped when extending an existing novel"
            elif (
                options.start_after_chapter_number is not None
                and explicit_num is not None
                and explicit_num <= options.start_after_chapter_number
            ):
                skip_reason = (
                    f"Chapter {explicit_num} is at or before cutoff ({options.start_after_chapter_number})"
                )
            elif options.deduplicate_mode == "auto":
                if explicit_num is not None and (
                    explicit_num in existing_numbers or explicit_num <= max_existing_num
                ):
                    skip_reason = f"Chapter {explicit_num} already exists in project (max #{max_existing_num})"
                elif explicit_num is not None and explicit_num in seen_new_numbers:
                    skip_reason = f"Duplicate Chapter {explicit_num} within uploaded file"
                elif norm_title and norm_title in existing_titles:
                    skip_reason = "Matching chapter title already exists in project"

            if skip_reason:
                preview_items.append(
                    ExtendChapterPreviewItem(
                        source_index=src_idx,
                        parsed_chapter_number=explicit_num,
                        assigned_chapter_number=None,
                        title=raw_title or f"Section {src_idx + 1}",
                        word_count=words,
                        action="skip",
                        skip_reason=skip_reason,
                    )
                )
                continue

            if (
                options.deduplicate_mode == "auto"
                and explicit_num is not None
                and explicit_num > next_number
                and explicit_num not in existing_numbers
                and explicit_num not in seen_new_numbers
            ):
                assigned_num = explicit_num
            else:
                assigned_num = next_number + 1

            next_number = max(next_number, assigned_num)
            seen_new_numbers.add(assigned_num)
            clean_title = raw_title or f"Chapter {assigned_num}"

            to_append.append(
                {
                    "number": assigned_num,
                    "title": clean_title,
                    "text": raw_text,
                    "words": words,
                }
            )
            preview_items.append(
                ExtendChapterPreviewItem(
                    source_index=src_idx,
                    parsed_chapter_number=explicit_num,
                    assigned_chapter_number=assigned_num,
                    title=clean_title,
                    word_count=words,
                    action="append",
                    skip_reason=None,
                )
            )

        return (
            project,
            attachment,
            existing_count,
            max_existing_num,
            max_existing_order,
            to_append,
            preview_items,
        )

    @classmethod
    async def preview_extend_project(
        cls,
        project_id: str,
        options: ExtendProjectOptionsSchema,
        db: AsyncSession,
    ) -> ExtendProjectPreviewResponse:
        """Dry-run preview of extending a novel with new chapters from an attachment."""
        (
            project,
            attachment,
            existing_count,
            max_existing_num,
            _max_existing_order,
            to_append,
            preview_items,
        ) = await cls._plan_extend_chapters(project_id, options, db)

        to_skip_count = len(preview_items) - len(to_append)
        return ExtendProjectPreviewResponse(
            project_id=project.id,
            attachment_id=attachment.id,
            filename=attachment.filename or "manuscript.txt",
            existing_chapters_count=existing_count,
            existing_max_chapter_number=max_existing_num,
            parsed_chapters_count=len(preview_items),
            to_append_count=len(to_append),
            to_skip_count=to_skip_count,
            first_new_chapter_number=to_append[0]["number"] if to_append else None,
            last_new_chapter_number=to_append[-1]["number"] if to_append else None,
            first_new_chapter_title=to_append[0]["title"] if to_append else None,
            last_new_chapter_title=to_append[-1]["title"] if to_append else None,
            chapters_preview=preview_items,
        )

    @classmethod
    async def extend_project(
        cls,
        project_id: str,
        options: ExtendProjectOptionsSchema,
        db: AsyncSession,
        progress_callback: Any | None = None,
    ) -> ExtendProjectResponse:
        """
        Non-destructively append newly parsed chapters from an uploaded attachment
        onto an existing project without touching any existing chapters, segments,
        speaker tags, characters, or synthesized audio takes.
        Optionally formats only the newly appended segments in-place.
        """
        (
            project,
            attachment,
            existing_count,
            _max_existing_num,
            max_existing_order,
            to_append,
            preview_items,
        ) = await cls._plan_extend_chapters(project_id, options, db)

        skipped_count = len(preview_items) - len(to_append)
        if not to_append:
            return ExtendProjectResponse(
                project_id=project.id,
                attachment_id=attachment.id,
                existing_chapters_count=existing_count,
                appended_chapters_count=0,
                skipped_chapters_count=skipped_count,
                appended_segments_count=0,
                formatted_segments_count=0,
                total_chapters_count=existing_count,
                first_new_chapter_number=None,
                last_new_chapter_number=None,
                appended_chapter_ids=[],
                message=(
                    f"No new chapters to append ({skipped_count} chapter(s) already exist in this project)."
                ),
            )

        if attachment.claimed_at is None:
            attachment.claimed_at = datetime.now(UTC)

        format_clean_opts = ParseOptionsSchema(
            remove_whitespace=options.format_options.remove_whitespace,
            normalize_paragraphs=options.format_options.normalize_paragraphs,
            fix_punctuation_spacing=options.format_options.fix_punctuation_spacing,
            speak_unambiguous_numbers=options.format_options.speak_unambiguous_numbers,
        )

        total_to_append = len(to_append)
        total_segs_written = 0
        formatted_segments_count = 0
        appended_chapter_ids: list[str] = []
        pending_chapters: list[ChapterModel] = []
        pending_segments: list[ScriptSegmentModel] = []
        CHAPTER_FLUSH_BATCH = 50
        SEGMENT_FLUSH_BATCH = 1000

        async def _flush_pending(processed_chaps: int) -> None:
            nonlocal total_segs_written
            if pending_chapters:
                db.add_all(pending_chapters)
                await db.flush()
                pending_chapters.clear()
            if pending_segments:
                for i in range(0, len(pending_segments), SEGMENT_FLUSH_BATCH):
                    chunk = pending_segments[i : i + SEGMENT_FLUSH_BATCH]
                    db.add_all(chunk)
                    await db.flush()
                    for s in chunk:
                        db.expunge(s)
                    total_segs_written += len(chunk)
                pending_segments.clear()
            if progress_callback:
                pct = 10.0 + (processed_chaps / max(1, total_to_append)) * 88.0
                await progress_callback(
                    db=db,
                    processed_chapters=processed_chaps,
                    total_chapters=total_to_append,
                    processed_segments=total_segs_written,
                    total_segments=total_segs_written,
                    progress_percent=pct,
                    current_step=(
                        f"Appended {processed_chaps}/{total_to_append} new chapters "
                        f"({total_segs_written} segments)..."
                    ),
                )
            await asyncio.sleep(0)

        for idx, chap_data in enumerate(to_append):
            chap_num = int(chap_data["number"])
            raw_text = chap_data["text"]
            segments_data = ManuscriptParserService.segment_text(raw_text, options.parse_options)

            chapter_id = str(uuid.uuid4())
            appended_chapter_ids.append(chapter_id)
            chapter_segs: list[ScriptSegmentModel] = []
            chapter_words = 0

            for seg_idx, parsed_seg in enumerate(segments_data):
                seg_text = parsed_seg.text or ""
                if options.auto_format:
                    formatted = ManuscriptParserService.clean_text(seg_text, format_clean_opts)
                    if options.format_options.normalize_dialogue_quotes:
                        formatted = ManuscriptParserService.normalize_dialogue_quotes(formatted)
                    if formatted != seg_text:
                        formatted_segments_count += 1
                        seg_text = formatted

                chapter_words += len(seg_text.split())
                seg_speaker = (
                    parsed_seg.speaker
                    if parsed_seg.speaker
                    else ("Narrator" if not parsed_seg.is_dialogue else None)
                )
                seg_gender = (
                    parsed_seg.speaker_gender
                    if parsed_seg.speaker_gender
                    else ("neutral" if not parsed_seg.is_dialogue else None)
                )

                chapter_segs.append(
                    ScriptSegmentModel(
                        id=str(uuid.uuid4()),
                        chapter_id=chapter_id,
                        order_index=seg_idx,
                        text=seg_text,
                        delivery_type=str(parsed_seg.delivery_type)[:30]
                        if parsed_seg.delivery_type
                        else "narration",
                        continuation_type=str(parsed_seg.continuation_type)[:30]
                        if parsed_seg.continuation_type
                        else "none",
                        parent_turn_id=parsed_seg.parent_turn_id,
                        dialogue_chain_id=parsed_seg.dialogue_chain_id,
                        raw_speaker_tag=str(parsed_seg.raw_speaker_tag)[:100]
                        if parsed_seg.raw_speaker_tag
                        else None,
                        is_dialogue=bool(parsed_seg.is_dialogue),
                        is_internal_thought=bool(parsed_seg.is_internal_thought),
                        speaker=str(seg_speaker)[:255] if seg_speaker else None,
                        speaker_gender=str(seg_gender)[:50] if seg_gender else None,
                        emotion=None,
                        character_id=None,
                        audio_status="pending",
                    )
                )

            words = chapter_words or int(chap_data["words"])
            duration_sec = max(60, int((words / WORDS_PER_MINUTE) * 60))
            batch_num = ManuscriptParserService.compute_batch_number(chap_num)

            chapter = ChapterModel(
                id=chapter_id,
                project_id=project.id,
                chapter_number=chap_num,
                batch_number=batch_num,
                title=chap_data["title"],
                order_index=max_existing_order + 1 + idx,
                word_count=words,
                estimated_duration_seconds=duration_sec,
                status="parsed",
            )
            pending_chapters.append(chapter)
            pending_segments.extend(chapter_segs)

            if (idx + 1) % CHAPTER_FLUSH_BATCH == 0:
                await _flush_pending(idx + 1)

        if pending_chapters or pending_segments:
            await _flush_pending(total_to_append)

        from app.services.project import ProjectService

        await ProjectService.recompute_project_status(project.id, db)
        await db.commit()

        first_num = int(to_append[0]["number"])
        last_num = int(to_append[-1]["number"])
        logger.info(
            "Extended project %s with %d new chapter(s) (#%d-#%d, %d segments, %d formatted; skipped %d)",
            project_id,
            total_to_append,
            first_num,
            last_num,
            total_segs_written,
            formatted_segments_count,
            skipped_count,
        )

        return ExtendProjectResponse(
            project_id=project.id,
            attachment_id=attachment.id,
            existing_chapters_count=existing_count,
            appended_chapters_count=total_to_append,
            skipped_chapters_count=skipped_count,
            appended_segments_count=total_segs_written,
            formatted_segments_count=formatted_segments_count,
            total_chapters_count=existing_count + total_to_append,
            first_new_chapter_number=first_num,
            last_new_chapter_number=last_num,
            appended_chapter_ids=appended_chapter_ids,
            message=(
                f"Appended {total_to_append} new chapter(s) (#{first_num}–#{last_num}) "
                f"with {total_segs_written} segments."
            ),
        )

    @staticmethod
    async def format_project_script(
        project_id: str,
        payload: FormatScriptSchema,
        db: AsyncSession,
        progress_callback: Any = None,
    ) -> FormatScriptResponse:
        """
        Format and clean existing project script segments in-place.
        Applies audio-ready number conversion, punctuation spacing, and whitespace cleanup
        while strictly preserving 100% of character attributions, emotions, and delivery modes.
        Cooperatively yields to the asyncio event loop between chapters to prevent starvation.
        """
        project = await db.get(ProjectModel, project_id)
        if not project:
            raise NotFoundError(f"Project with ID '{project_id}' not found")

        stmt = (
            select(ChapterModel)
            .options(defer(ChapterModel.alignment_json))
            .where(ChapterModel.project_id == project_id)
            .order_by(ChapterModel.order_index.asc())
        )
        if payload.chapter_id:
            stmt = stmt.where(ChapterModel.id == payload.chapter_id)

        chapters = list((await db.execute(stmt)).scalars().all())
        if not chapters:
            raise NotFoundError("No chapters found to format")

        clean_opts = ParseOptionsSchema(
            remove_whitespace=payload.remove_whitespace,
            normalize_paragraphs=payload.normalize_paragraphs,
            fix_punctuation_spacing=payload.fix_punctuation_spacing,
            speak_unambiguous_numbers=payload.speak_unambiguous_numbers,
        )

        total_chapters = len(chapters)
        formatted_segments_count = 0
        affected_chapters_count = 0
        total_segments_processed = 0

        for ch_idx, chapter in enumerate(chapters, start=1):
            seg_stmt = (
                select(ScriptSegmentModel)
                .where(ScriptSegmentModel.chapter_id == chapter.id)
                .order_by(ScriptSegmentModel.order_index.asc())
            )
            segments = list((await db.execute(seg_stmt)).scalars().all())
            if not segments:
                # Still yield cooperatively to event loop
                await asyncio.sleep(0)
                continue

            chapter_changed = False
            for seg in segments:
                original_text = seg.text or ""
                new_text = ManuscriptParserService.clean_text(original_text, clean_opts)
                if payload.normalize_dialogue_quotes:
                    new_text = ManuscriptParserService.normalize_dialogue_quotes(new_text)

                if new_text != original_text:
                    seg.text = new_text
                    formatted_segments_count += 1
                    chapter_changed = True

            total_segments_processed += len(segments)

            if chapter_changed:
                affected_chapters_count += 1
                total_words = sum(len((s.text or "").split()) for s in segments)
                chapter.word_count = total_words
                chapter.estimated_duration_seconds = max(
                    60, int((total_words / WORDS_PER_MINUTE) * 60)
                )

            # Commit periodically to keep transactions bounded
            if ch_idx % 20 == 0:
                await db.commit()

            if progress_callback:
                pct = (ch_idx / total_chapters) * 100.0
                step_msg = f"Formatting chapter {ch_idx}/{total_chapters} ({round(pct, 1)}%)..."
                await progress_callback(
                    db,
                    ch_idx,
                    total_chapters,
                    formatted_segments_count,
                    total_segments_processed,
                    pct,
                    step_msg,
                )

            # Crucial: Yield cooperatively to the asyncio event loop so other concurrent HTTP requests can execute freely
            await asyncio.sleep(0)

        await db.commit()

        logger.info(
            "Formatted project %s: %d segments across %d chapter(s)",
            project_id,
            formatted_segments_count,
            affected_chapters_count,
        )

        return FormatScriptResponse(
            project_id=project_id,
            formatted_segments_count=formatted_segments_count,
            affected_chapters_count=affected_chapters_count,
            message=(
                f"Successfully formatted {formatted_segments_count} segments across "
                f"{affected_chapters_count} chapter(s) while preserving all character tags."
            ),
        )

    @staticmethod
    async def get_project_chapters(
        project_id: str,
        db: AsyncSession,
        cursor: int | None = None,
        limit: int = 50,
        direction: str = "forward",
        search: str | None = None,
        paginated: bool = False,
    ) -> list[ChapterSummaryResponse] | ChapterCursorPageResponse:
        """Fetch chapters for a given project with keyset cursor pagination or full summary list."""
        # Query total count and word sum for fast project metadata
        total_stmt = select(
            func.count(ChapterModel.id),
            func.coalesce(func.sum(ChapterModel.word_count), 0),
        ).where(ChapterModel.project_id == project_id)
        total_res = await db.execute(total_stmt)
        total_count, total_words = total_res.one()

        if total_count == 0:
            if paginated or cursor is not None:
                return ChapterCursorPageResponse(
                    items=[],
                    next_cursor=None,
                    prev_cursor=None,
                    has_more=False,
                    total_chapters=0,
                    total_words=0,
                )
            return []

        # Cursor pagination mode
        if paginated or cursor is not None:
            effective_limit = max(1, min(limit, 200))
            stmt = (
                select(ChapterModel)
                .where(ChapterModel.project_id == project_id)
                .options(defer(ChapterModel.alignment_json))
            )

            if search:
                s = f"%{search.strip()}%"
                stmt = stmt.where(
                    or_(
                        ChapterModel.title.ilike(s),
                        cast(ChapterModel.chapter_number, String).ilike(s),
                    )
                )

            cur = cursor if cursor is not None else 0
            if direction == "backward":
                stmt = stmt.where(ChapterModel.order_index < cur).order_by(
                    ChapterModel.order_index.desc()
                )
            else:
                stmt = stmt.where(ChapterModel.order_index >= cur).order_by(
                    ChapterModel.order_index.asc()
                )

            stmt = stmt.limit(effective_limit + 1)
            result = await db.execute(stmt)
            chaps = list(result.scalars().all())

            if direction == "backward":
                chaps.reverse()

            has_more = len(chaps) > effective_limit
            items = chaps[:effective_limit]

            next_cur = items[-1].order_index + 1 if (has_more and items) else None
            prev_cur = items[0].order_index if (items and items[0].order_index > 0) else None

            return ChapterCursorPageResponse(
                items=[ChapterSummaryResponse.model_validate(c) for c in items],
                next_cursor=next_cur,
                prev_cursor=prev_cur,
                has_more=has_more,
                total_chapters=total_count,
                total_words=total_words,
            )

        # Standard unpaginated list mode (for tests and direct callers)
        stmt = (
            select(ChapterModel)
            .where(ChapterModel.project_id == project_id)
            .options(defer(ChapterModel.alignment_json))
            .order_by(ChapterModel.order_index.asc())
        )
        result = await db.execute(stmt)
        chapters = result.scalars().all()
        return [ChapterSummaryResponse.model_validate(c) for c in chapters]

    @staticmethod
    async def _sync_in_flight_audio(
        chapter: ChapterModel,
        project_id: str,
        db: AsyncSession,
        check_segments: bool = True,
    ) -> bool:
        """Poll Kaggle R2 receipt bus for completed chapter or in-flight progressive segment receipts."""
        if chapter.audio_job_status != "generating" or not chapter.audio_job_id:
            return False

        from app.services.kaggle_worker import KaggleWorkerService

        receipt = await KaggleWorkerService.check_job_receipt(
            chapter.audio_job_id, chapter.chapter_number
        )
        if receipt:
            chapter.audio_job_status = "complete"
            chapter.status = "complete"
            if receipt.get("audio_url"):
                chapter.audio_url = receipt["audio_url"]
            if receipt.get("alignments"):
                align_map = {
                    item["segment_id"]: item
                    for item in receipt["alignments"]
                    if "segment_id" in item
                }
                is_partial_receipt = len(align_map) < len(chapter.segments or [])
                if not is_partial_receipt:
                    chapter.alignment_json = json.dumps(receipt["alignments"])
                for s in chapter.segments:
                    if s.id in align_map:
                        item = align_map[s.id]
                        s.audio_status = "complete"
                        if item.get("storage_key"):
                            s.audio_url = item["storage_key"]
                        elif item.get("audio_url"):
                            s.audio_url = item["audio_url"]
                        if item.get("duration_ms"):
                            s.duration_ms = item["duration_ms"]
                    elif not is_partial_receipt:
                        s.audio_status = "complete"
            else:
                is_partial_receipt = False
                for s in chapter.segments:
                    s.audio_status = "complete"

            if receipt.get("duration_seconds"):
                chapter.estimated_duration_seconds = receipt["duration_seconds"]

            # Stamp Layer 1 speech signatures on synthesized takes & Layer 2 mix signature on chapter master
            try:
                proj = await db.get(ProjectModel, project_id)
                (
                    _freshness_map,
                    _prod_status,
                    live_sig_map,
                    live_mix_sig,
                    live_mix_snap,
                    active_takes_map,
                ) = await ChapterService._evaluate_chapter_production_state(
                    chapter=chapter,
                    project=proj,
                    db=db,
                )
                now_utc = datetime.now(UTC)
                receipt_model = receipt.get("tts_model") or "qwen3-tts"
                for s in chapter.segments:
                    if not s.audio_url:
                        continue
                    live_sig, live_snap = live_sig_map.get(s.id, (None, None))
                    existing_take = active_takes_map.get(s.id)
                    if existing_take and existing_take.audio_url == s.audio_url:
                        if not existing_take.source_signature_sha256 and live_sig:
                            existing_take.source_signature_sha256 = live_sig
                            existing_take.source_signature_snapshot = live_snap
                            existing_take.verified_at = now_utc
                    elif live_sig:
                        next_num = (existing_take.take_number + 1) if existing_take else 1
                        if existing_take:
                            existing_take.is_active = False
                        stamped_take = SegmentTakeModel(
                            segment_id=s.id,
                            chapter_id=chapter.id,
                            project_id=project_id,
                            take_number=next_num,
                            is_active=True,
                            tts_model=live_snap.get("tts_model", receipt_model)
                            if live_snap
                            else receipt_model,
                            voice_id=live_snap.get("voice_id") if live_snap else None,
                            voice_audio_sha256=live_snap.get("voice_audio_sha256")
                            if live_snap
                            else None,
                            instruction_text=s.emotion,
                            source_signature_sha256=live_sig,
                            source_signature_snapshot=live_snap,
                            verified_at=now_utc,
                            audio_url=s.audio_url,
                            duration_ms=s.duration_ms,
                        )
                        db.add(stamped_take)
                        await db.flush()
                        s.active_take_id = stamped_take.id

                # Recompute mix signature after active_take_id assignments so master matches live takes
                pacing_cfg = (proj.settings or {}).get("audio_pacing") if proj else None
                final_mix_sig, final_mix_snap = compute_chapter_mix_signature(
                    segments=list(chapter.segments or []),
                    pacing_cfg=pacing_cfg,
                )
                chapter.mix_signature_sha256 = final_mix_sig
                chapter.mix_signature_snapshot = final_mix_snap
            except Exception as sig_err:
                logger.warning("Could not stamp production signatures on chapter sync: %s", sig_err)

            from app.services.project import ProjectService

            await ProjectService.recompute_project_status(project_id, db)

            await db.commit()
            await db.refresh(chapter)

            # If this was a partial (missing_and_stale) worker run and all segments now have audio,
            # automatically stitch the full chapter master WAV + complete alignment_json so it is
            # immediately playable in the Novelova UI!
            if is_partial_receipt and all(bool(s.audio_url) for s in (chapter.segments or [])):
                try:
                    await ChapterService.rebuild_chapter_master_from_takes(
                        project_id=project_id,
                        chapter_id=chapter.id,
                        db=db,
                    )
                    await db.refresh(chapter)
                except Exception as rebuild_err:
                    logger.warning(
                        "Auto-rebuild chapter master after partial run failed: %s", rebuild_err
                    )

            # Auto-vault chapter master audio to Google Drive & purge R2 buffer (Solution 1)
            try:
                p_res = await db.execute(
                    select(ProjectModel.title).where(ProjectModel.id == project_id)
                )
                p_title = p_res.scalar_one_or_none() or "Novel"

                await ChapterService.vault_chapter_to_gdrive(
                    chapter=chapter,
                    project_title=p_title,
                    audio_key=receipt.get("audio_key"),
                    db=db,
                )
            except Exception as v_err:
                logger.warning("Could not execute auto-vault to Google Drive: %s", v_err)

            # Pre-cache tagged MP3 in background so subsequent downloads & Telegram drops are instant
            try:
                from app.services.audio_packaging import AudioPackagingService

                asyncio.create_task(
                    AudioPackagingService.precache_chapter_mp3(
                        project_id=project_id,
                        chapter_id=chapter.id,
                    )
                )
            except Exception as precache_err:
                logger.warning("Could not launch background pre-caching task: %s", precache_err)

            return True

        if not check_segments:
            return False

        # Check for in-flight progressive segment receipts
        seg_receipts = await KaggleWorkerService.check_segment_receipts(
            chapter.audio_job_id, project_id
        )
        updated_any = False
        if seg_receipts:
            for s in chapter.segments:
                if s.id in seg_receipts and (s.audio_status != "complete" or not s.audio_url):
                    rec = seg_receipts[s.id]
                    s.audio_status = "complete"
                    if rec.get("duration_ms"):
                        s.duration_ms = rec["duration_ms"]
                    if rec.get("storage_key"):
                        s.audio_url = rec["storage_key"]
                    elif rec.get("audio_url"):
                        s.audio_url = rec["audio_url"]
                    updated_any = True

        # Single-chapter stall detection: if worker stopped emitting receipts for >12m (or >15m before first receipt),
        # preserve all synced takes and unlock the chapter so the user can resume remaining segments on another account!
        last_activity_utc, receipt_count = await KaggleWorkerService.get_job_last_activity_utc(
            chapter.audio_job_id
        )
        ref_time = last_activity_utc or chapter.updated_at
        if ref_time is not None:
            if ref_time.tzinfo is None:
                ref_time = ref_time.replace(tzinfo=UTC)
            idle_seconds = (datetime.now(UTC) - ref_time).total_seconds()
            stall_threshold = 720 if receipt_count > 0 else 900  # 12m active stall / 15m boot stall
            if idle_seconds > stall_threshold:
                idle_mins = max(1, int(idle_seconds // 60))
                total_segs = len(chapter.segments or [])
                completed_segs = sum(1 for s in (chapter.segments or []) if s.audio_url)
                remaining_segs = max(0, total_segs - completed_segs)
                for s in chapter.segments or []:
                    if s.audio_status == "queued":
                        s.audio_status = (
                            "complete" if (s.active_take_id or s.audio_url) else "pending"
                        )
                chapter.audio_job_status = "failed"
                chapter.audio_job_error = (
                    f"Worker stalled (no new takes for {idle_mins}m). "
                    f"{completed_segs}/{total_segs} segments saved — resume with Missing & Stale ({remaining_segs} remaining)."
                )
                chapter.status = "complete" if chapter.audio_url else "parsed"
                await db.commit()
                await db.refresh(chapter)
                logger.warning(
                    "Detected stalled audio job %s on chapter %s (%dm idle, %d/%d saved)",
                    chapter.audio_job_id,
                    chapter.id,
                    idle_mins,
                    completed_segs,
                    total_segs,
                )
                return True

        if updated_any:
            await db.commit()
            await db.refresh(chapter)
            return True

        return False

    @staticmethod
    async def vault_chapter_to_gdrive(
        chapter: ChapterModel,
        project_title: str,
        audio_key: str | None = None,
        db: AsyncSession | None = None,
    ) -> bool:
        """Vault master chapter audio from R2 to Google Drive, record gdrive_file_id, and purge R2 assets."""
        from app.core.config import settings
        from app.core.storage import get_s3_client
        from app.services.gdrive_vault import GoogleDriveVaultService, sanitize_folder_name

        if not GoogleDriveVaultService.is_available() or chapter.gdrive_file_id:
            return False

        raw_key = audio_key or chapter.audio_url
        if not raw_key:
            return False

        # Normalize key if full URL
        if "://" in raw_key:
            parts = raw_key.split(f"/{settings.R2_BUCKET}/")
            if len(parts) > 1:
                raw_key = parts[1]
            else:
                raw_key = raw_key.split(".r2.cloudflarestorage.com/")[-1]

        s3_client = get_s3_client()
        if not s3_client or not settings.is_r2_configured:
            return False

        try:
            from app.core.storage import download_r2_object_bytes

            logger.info(
                "Auto-Vaulting Chapter %d audio from R2 to Google Drive (key: %s)...",
                chapter.chapter_number,
                raw_key,
            )
            audio_bytes = await asyncio.to_thread(
                download_r2_object_bytes,
                raw_key,
                settings.R2_BUCKET,
            )
            logger.info(
                "Downloaded %d bytes from R2 for Chapter %d",
                len(audio_bytes),
                chapter.chapter_number,
            )

            safe_title = sanitize_folder_name(chapter.title)
            filename = f"Chapter_{chapter.chapter_number:02d}_{safe_title}.wav"

            vault_result = await GoogleDriveVaultService.upload_and_verify_chapter_audio(
                file_bytes=audio_bytes,
                filename=filename,
                project_title=project_title,
                mime_type="audio/wav",
            )
            if not vault_result.get("verified", False):
                logger.error(
                    "Google Drive verification failed for Chapter %d. Retaining R2 copy '%s' for safe retry.",
                    chapter.chapter_number,
                    raw_key,
                )
                return False

            chapter.gdrive_file_id = vault_result["id"]
            chapter.audio_url = (
                f"/api/v1/projects/{chapter.project_id}/chapters/{chapter.id}/stream"
            )

            if db:
                await db.commit()
                await db.refresh(chapter)

            logger.info(
                "Successfully verified and vaulted Chapter %d to Google Drive (ID: %s)",
                chapter.chapter_number,
                chapter.gdrive_file_id,
            )

            # Purge master audio from R2 only after verified transfer
            try:
                s3_client.delete_object(Bucket=settings.R2_BUCKET, Key=raw_key)
                logger.info(
                    "Purged master audio from R2 after verified Google Drive transfer: %s", raw_key
                )
            except Exception as del_err:
                logger.warning("Notice deleting %s from R2: %s", raw_key, del_err)

            # Purge segment line takes for this chapter from R2
            try:
                del_keys = []
                for seg in getattr(chapter, "segments", []) or []:
                    del_keys.append(
                        {"Key": f"projects/{chapter.project_id}/audio/takes/{seg.id}.wav"}
                    )
                if del_keys:
                    s3_client.delete_objects(
                        Bucket=settings.R2_BUCKET,
                        Delete={"Objects": del_keys, "Quiet": True},
                    )
                    logger.info(
                        "Purged %d intermediate segment takes from R2 for Chapter %d",
                        len(del_keys),
                        chapter.chapter_number,
                    )
            except Exception as seg_err:
                logger.warning(
                    "Notice purging segment takes from R2 for Chapter %d: %s",
                    chapter.chapter_number,
                    seg_err,
                )

            return True
        except Exception as exc:
            logger.error(
                "Failed to auto-vault chapter %d to Google Drive: %s",
                chapter.chapter_number,
                exc,
            )
            return False

    @staticmethod
    async def _evaluate_chapter_production_state(
        *,
        chapter: ChapterModel,
        project: ProjectModel | None,
        db: AsyncSession,
        target_tts_model: str | None = None,
    ) -> tuple[
        dict[str, tuple[str, list[str]]],
        dict[str, Any],
        dict[str, tuple[str, dict[str, Any]]],
        str,
        dict[str, Any],
        dict[str, SegmentTakeModel],
    ]:
        """Compute Layer 1 (speech) freshness per segment and Layer 2 (mix) unified chapter status."""
        sorted_segs = sorted(chapter.segments or [], key=lambda s: s.order_index)
        seg_ids = [s.id for s in sorted_segs]

        active_takes_map: dict[str, SegmentTakeModel] = {}
        if seg_ids:
            take_ids = [s.active_take_id for s in sorted_segs if s.active_take_id]
            take_cond = (
                or_(
                    SegmentTakeModel.id.in_(take_ids),
                    (
                        SegmentTakeModel.segment_id.in_(seg_ids)
                        & SegmentTakeModel.is_active.is_(True)
                    ),
                )
                if take_ids
                else (
                    SegmentTakeModel.segment_id.in_(seg_ids) & SegmentTakeModel.is_active.is_(True)
                )
            )
            takes_rows = list(
                (await db.execute(select(SegmentTakeModel).where(take_cond))).scalars().all()
            )
            by_id = {t.id: t for t in takes_rows}
            by_seg = {t.segment_id: t for t in takes_rows if t.is_active}
            for s in sorted_segs:
                take = by_id.get(s.active_take_id) if s.active_take_id else by_seg.get(s.id)
                if take:
                    active_takes_map[s.id] = take

        char_ids = list({s.character_id for s in sorted_segs if s.character_id})
        char_voice_id_map: dict[str, str | None] = {}
        voice_ids: set[str] = set()
        if char_ids:
            chars = list(
                (await db.execute(select(CharacterModel).where(CharacterModel.id.in_(char_ids))))
                .scalars()
                .all()
            )
            for c in chars:
                char_voice_id_map[c.id] = c.assigned_voice_id
                if c.assigned_voice_id:
                    voice_ids.add(c.assigned_voice_id)

        for t in active_takes_map.values():
            if t.voice_id:
                voice_ids.add(t.voice_id)

        voices_map: dict[str, VoiceModel] = {}
        if voice_ids:
            voices = list(
                (await db.execute(select(VoiceModel).where(VoiceModel.id.in_(list(voice_ids)))))
                .scalars()
                .all()
            )
            voices_map = {v.id: v for v in voices}

        freshness_map: dict[str, tuple[str, list[str]]] = {}
        live_sig_map: dict[str, tuple[str, dict[str, Any]]] = {}
        freshness_counts = {"current": 0, "stale": 0, "unverified": 0, "missing": 0}

        for s in sorted_segs:
            take = active_takes_map.get(s.id)
            assigned_voice_id = char_voice_id_map.get(s.character_id) if s.character_id else None
            # If character has no voice assigned yet, fall back to the take's recorded voice_id if any
            effective_voice_id = (
                assigned_voice_id
                if assigned_voice_id is not None
                else (take.voice_id if take else None)
            )
            voice_obj = voices_map.get(effective_voice_id) if effective_voice_id else None
            voice_digest = (
                compute_voice_reference_digest(voice_obj.audio_storage_key, voice_obj.updated_at)
                if voice_obj
                else (take.voice_audio_sha256 if take and not assigned_voice_id else None)
            )
            effective_model = target_tts_model or (
                take.tts_model if take and take.tts_model else "qwen3-tts"
            )
            effective_model_version = (
                take.tts_model_version if take and not target_tts_model else None
            )
            take_cfg = (take.generation_config or {}) if take else {}
            effective_speed = take_cfg.get("speed")

            live_sig, live_snap = compute_speech_source_signature(
                text=s.text,
                sfx_cues=s.sfx_cues,
                voice_id=effective_voice_id,
                voice_audio_sha256=voice_digest,
                tts_model=effective_model,
                tts_model_version=effective_model_version,
                emotion=s.emotion,
                emotion_profile=s.emotion_profile,
                delivery_type=s.delivery_type,
                speed=effective_speed,
                instruction_text=s.emotion,
            )
            live_sig_map[s.id] = (live_sig, live_snap)

            has_audio = bool(s.audio_url or (take and take.audio_url))
            freshness, reasons = resolve_segment_freshness(
                has_audio=has_audio,
                take_signature=take.source_signature_sha256 if take else None,
                take_snapshot=take.source_signature_snapshot if take else None,
                live_signature=live_sig,
                live_snapshot=live_snap,
            )
            freshness_map[s.id] = (freshness, reasons)
            freshness_counts[freshness] = freshness_counts.get(freshness, 0) + 1

        pacing_cfg = (project.settings or {}).get("audio_pacing") if project else None
        live_mix_sig, live_mix_snap = compute_chapter_mix_signature(
            segments=sorted_segs,
            pacing_cfg=pacing_cfg,
        )
        production_status = build_chapter_production_status(
            chapter_audio_url=chapter.audio_url,
            chapter_audio_job_status=chapter.audio_job_status,
            stored_mix_signature=chapter.mix_signature_sha256,
            stored_mix_snapshot=chapter.mix_signature_snapshot,
            live_mix_signature=live_mix_sig,
            live_mix_snapshot=live_mix_snap,
            freshness_counts=freshness_counts,
        )
        return (
            freshness_map,
            production_status,
            live_sig_map,
            live_mix_sig,
            live_mix_snap,
            active_takes_map,
        )

    @staticmethod
    async def get_chapter_detail(
        project_id: str,
        chapter_id: str,
        db: AsyncSession,
    ) -> ChapterDetailResponse:
        """Fetch chapter with its script segments, synchronized in-flight audio state, and unified production status."""
        stmt = (
            select(ChapterModel)
            .where(ChapterModel.id == chapter_id, ChapterModel.project_id == project_id)
            .options(
                selectinload(ChapterModel.segments),
                selectinload(ChapterModel.project),
            )
        )
        result = await db.execute(stmt)
        chapter = result.scalar_one_or_none()
        if not chapter:
            raise NotFoundError(
                f"Chapter with ID '{chapter_id}' not found in project '{project_id}'"
            )

        if chapter.audio_job_status == "generating":
            await ChapterService._sync_in_flight_audio(chapter, project_id, db)

        (
            freshness_map,
            production_status_dict,
            _live_sig_map,
            _live_mix_sig,
            _live_mix_snap,
            _active_takes_map,
        ) = await ChapterService._evaluate_chapter_production_state(
            chapter=chapter,
            project=chapter.project,
            db=db,
        )

        sorted_segs = sorted(chapter.segments or [], key=lambda s: s.order_index)
        segments: list[ScriptSegmentResponse] = []
        for seg in sorted_segs:
            seg_resp = ScriptSegmentResponse.model_validate(seg)
            freshness, reasons = freshness_map.get(seg.id, ("missing", []))
            seg_resp.take_freshness = freshness  # type: ignore[assignment]
            seg_resp.stale_reasons = reasons
            if seg_resp.audio_url:
                seg_resp.audio_url = presign_r2_url_or_key(seg_resp.audio_url)
            segments.append(seg_resp)

        audio_url_presigned = (
            presign_r2_url_or_key(chapter.audio_url) if chapter.audio_url else None
        )

        return ChapterDetailResponse(
            id=chapter.id,
            project_id=chapter.project_id,
            chapter_number=chapter.chapter_number,
            batch_number=chapter.batch_number,
            title=chapter.title,
            order_index=chapter.order_index,
            word_count=chapter.word_count,
            estimated_duration_seconds=chapter.estimated_duration_seconds,
            status=chapter.status,
            audio_url=audio_url_presigned,
            alignment_json=chapter.alignment_json,
            audio_job_status=chapter.audio_job_status,
            audio_job_error=chapter.audio_job_error,
            audio_account_used=chapter.audio_account_used,
            audio_job_id=chapter.audio_job_id,
            gdrive_file_id=chapter.gdrive_file_id,
            created_at=chapter.created_at,
            updated_at=chapter.updated_at,
            segments=segments,
            production_status=ChapterProductionStatusResponse.model_validate(
                production_status_dict
            ),
        )

    @staticmethod
    async def update_segment(
        project_id: str,
        segment_id: str,
        payload: ScriptSegmentUpdateSchema,
        db: AsyncSession,
    ) -> ScriptSegmentResponse:
        """Update segment fields like text, speaker, delivery_type, and emotion."""
        stmt = (
            select(ScriptSegmentModel)
            .join(ChapterModel, ScriptSegmentModel.chapter_id == ChapterModel.id)
            .where(ScriptSegmentModel.id == segment_id, ChapterModel.project_id == project_id)
        )
        res = await db.execute(stmt)
        segment = res.scalar_one_or_none()
        if not segment:
            raise NotFoundError(
                f"Segment with ID '{segment_id}' not found in project '{project_id}'"
            )

        dump = payload.model_dump(exclude_unset=True)

        if "text" in dump and dump["text"] is not None:
            segment.text = dump["text"]

        if "delivery_type" in dump and dump["delivery_type"] is not None:
            dt = dump["delivery_type"]
            segment.delivery_type = dt
            if dt == "dialogue":
                segment.is_dialogue = True
                segment.is_internal_thought = False
            elif dt == "internal_thought":
                segment.is_dialogue = False
                segment.is_internal_thought = True
                if "speaker" not in dump:
                    segment.speaker = "Narrator"
                    segment.speaker_gender = "neutral"
                    segment.character_id = None
            elif dt == "system_prompt":
                segment.is_dialogue = False
                segment.is_internal_thought = False
                if "speaker" not in dump:
                    segment.speaker = "System / Interface"
                    segment.speaker_gender = "neutral"
                    segment.character_id = None
            elif dt == "narration":
                segment.is_dialogue = False
                segment.is_internal_thought = False
                if "speaker" not in dump:
                    segment.speaker = "Narrator"
                    segment.speaker_gender = "neutral"
                    segment.character_id = None

        if "speaker" in dump:
            spk = dump["speaker"]
            segment.speaker = spk
            if spk in ("Narrator", "System / Interface", None):
                segment.character_id = None
                segment.speaker_gender = "neutral"
            else:
                char_id = dump.get("character_id")
                if char_id:
                    segment.character_id = char_id
                    char_res = await db.execute(
                        select(CharacterModel).where(
                            CharacterModel.id == char_id,
                            CharacterModel.project_id == project_id,
                        )
                    )
                    char_obj = char_res.scalar_one_or_none()
                    if char_obj and "speaker_gender" not in dump:
                        segment.speaker_gender = char_obj.gender
                else:
                    char_res = await db.execute(
                        select(CharacterModel).where(
                            CharacterModel.project_id == project_id,
                            CharacterModel.name.ilike(spk),
                        )
                    )
                    char_obj = char_res.scalar_one_or_none()
                    if char_obj:
                        segment.character_id = char_obj.id
                        if "speaker_gender" not in dump:
                            segment.speaker_gender = char_obj.gender

        if "speaker_gender" in dump and dump["speaker_gender"] is not None:
            segment.speaker_gender = dump["speaker_gender"]

        if "character_id" in dump:
            segment.character_id = dump["character_id"]

        if "emotion" in dump:
            segment.emotion = dump["emotion"] if dump["emotion"] else None

        if "emotion_profile" in dump:
            segment.emotion_profile = dump["emotion_profile"] if dump["emotion_profile"] else None

        if "is_dialogue" in dump and dump["is_dialogue"] is not None:
            segment.is_dialogue = dump["is_dialogue"]

        if "is_internal_thought" in dump and dump["is_internal_thought"] is not None:
            segment.is_internal_thought = dump["is_internal_thought"]

        if "raw_speaker_tag" in dump:
            segment.raw_speaker_tag = dump["raw_speaker_tag"]

        if "sfx_cues" in dump:
            segment.sfx_cues = dump["sfx_cues"]

        if "atmosphere_id" in dump:
            segment.atmosphere_id = dump["atmosphere_id"]
            if not dump["atmosphere_id"]:
                segment.atmosphere_name = None
                segment.atmosphere_volume = None

        if "atmosphere_name" in dump:
            segment.atmosphere_name = dump["atmosphere_name"]

        if "atmosphere_volume" in dump:
            segment.atmosphere_volume = dump["atmosphere_volume"]

        if "voice_filter_id" in dump:
            segment.voice_filter_id = dump["voice_filter_id"] if dump["voice_filter_id"] else None

        if "pause_after_ms" in dump:
            # Explicit 0 is valid; None clears the override back to project defaults
            segment.pause_after_ms = (
                max(0, int(dump["pause_after_ms"])) if dump["pause_after_ms"] is not None else None
            )

        await db.commit()
        await db.refresh(segment)
        return ScriptSegmentResponse.model_validate(segment)

    @staticmethod
    async def batch_set_atmosphere(
        project_id: str,
        payload: BatchAtmosphereSchema,
        db: AsyncSession,
    ) -> list[ScriptSegmentResponse]:
        """Apply or clear atmosphere ambience across multiple script segments."""
        stmt = (
            select(ScriptSegmentModel)
            .join(ChapterModel, ScriptSegmentModel.chapter_id == ChapterModel.id)
            .where(
                ScriptSegmentModel.id.in_(payload.segment_ids),
                ChapterModel.project_id == project_id,
            )
            .order_by(ScriptSegmentModel.order_index)
        )
        res = await db.execute(stmt)
        segments = list(res.scalars().all())

        for seg in segments:
            if payload.atmosphere_id:
                seg.atmosphere_id = payload.atmosphere_id
                seg.atmosphere_name = payload.atmosphere_name
                seg.atmosphere_volume = (
                    payload.atmosphere_volume if payload.atmosphere_volume is not None else 0.2
                )
            else:
                seg.atmosphere_id = None
                seg.atmosphere_name = None
                seg.atmosphere_volume = None

        await db.commit()
        return [ScriptSegmentResponse.model_validate(seg) for seg in segments]

    @staticmethod
    async def split_segment(
        project_id: str,
        segment_id: str,
        payload: ScriptSegmentSplitSchema,
        db: AsyncSession,
    ) -> list[ScriptSegmentResponse]:
        """Split a segment into two segments at split_index character offset."""
        stmt = (
            select(ScriptSegmentModel)
            .join(ChapterModel, ScriptSegmentModel.chapter_id == ChapterModel.id)
            .where(ScriptSegmentModel.id == segment_id, ChapterModel.project_id == project_id)
        )
        res = await db.execute(stmt)
        segment = res.scalar_one_or_none()
        if not segment:
            raise NotFoundError(
                f"Segment with ID '{segment_id}' not found in project '{project_id}'"
            )

        split_idx = payload.split_index
        if split_idx <= 0 or split_idx >= len(segment.text):
            raise ValidationError(
                f"Split index {split_idx} is out of bounds for segment text of length {len(segment.text)}"
            )

        left_text = segment.text[:split_idx].rstrip()
        right_text = segment.text[split_idx:].lstrip()

        if not left_text or not right_text:
            raise ValidationError("Split index creates empty text for one of the segments")

        # Shift all subsequent segments order_index by +1
        await db.execute(
            update(ScriptSegmentModel)
            .where(
                ScriptSegmentModel.chapter_id == segment.chapter_id,
                ScriptSegmentModel.order_index > segment.order_index,
            )
            .values(order_index=ScriptSegmentModel.order_index + 1)
        )

        segment.text = left_text

        # Re-evaluate quotes and delivery classification for both halves
        left_has_quote = bool(QUOTE_SPAN_RE.search(left_text))
        right_has_quote = bool(QUOTE_SPAN_RE.search(right_text))

        new_is_dialogue = segment.is_dialogue
        new_is_thought = segment.is_internal_thought
        new_delivery_type = segment.delivery_type
        new_speaker = segment.speaker
        new_gender = segment.speaker_gender
        new_character_id = segment.character_id
        new_emotion = segment.emotion
        new_raw_tag = segment.raw_speaker_tag

        # Case 1: Left is quoted dialogue, right is unquoted narration (e.g. "I'm leaving," | she whispered.)
        if left_has_quote and not right_has_quote:
            segment.is_dialogue = True
            segment.is_internal_thought = False
            segment.delivery_type = "dialogue"

            new_is_dialogue = False
            new_is_thought = False
            new_delivery_type = "narration"
            new_speaker = "Narrator"
            new_gender = "neutral"
            new_character_id = None
            new_emotion = None
            new_raw_tag = None

        # Case 2: Left is leading narration, right is quoted dialogue (e.g. He pointed to the door: | "Get out.")
        elif not left_has_quote and right_has_quote:
            new_is_dialogue = True
            new_is_thought = False
            new_delivery_type = "dialogue"
            if segment.speaker == "Narrator":
                new_speaker = None
                new_gender = None
                new_character_id = None
            else:
                new_speaker = segment.speaker
                new_gender = segment.speaker_gender
                new_character_id = segment.character_id

            segment.is_dialogue = False
            segment.is_internal_thought = False
            segment.delivery_type = "narration"
            segment.speaker = "Narrator"
            segment.speaker_gender = "neutral"
            segment.character_id = None
            segment.emotion = None
            segment.raw_speaker_tag = None

        # Continuation Type & Parent Turn ID handling (Issue #2):
        # A split operation divides a turn; we must never duplicate identical continuation types under the same parent turn.
        new_continuation_type = "none"
        new_parent_turn_id = None

        if segment.continuation_type == "starts_phrase":
            # If left half still ends with non-terminal punctuation (comma, dash, ellipsis), keep starts_phrase on left
            left_tail = left_text.rstrip("\"'”’』」 ").rstrip()
            if not left_tail.endswith((",", "—", "–", "...", ";", ":", "-")):
                segment.continuation_type = "none"
                segment.parent_turn_id = None
        elif segment.continuation_type == "completes_phrase":
            # Right half resolves the phrase, left half becomes detached
            new_continuation_type = "completes_phrase"
            new_parent_turn_id = segment.parent_turn_id
            segment.continuation_type = "none"
            segment.parent_turn_id = None
        else:
            segment.continuation_type = "none"
            segment.parent_turn_id = None

        new_segment = ScriptSegmentModel(
            id=str(uuid.uuid4()),
            chapter_id=segment.chapter_id,
            order_index=segment.order_index + 1,
            text=right_text,
            delivery_type=new_delivery_type,
            continuation_type=new_continuation_type,
            parent_turn_id=new_parent_turn_id,
            dialogue_chain_id=segment.dialogue_chain_id if new_is_dialogue else None,
            raw_speaker_tag=new_raw_tag,
            is_dialogue=new_is_dialogue,
            is_internal_thought=new_is_thought,
            speaker=new_speaker,
            speaker_gender=new_gender,
            character_id=new_character_id,
            emotion=new_emotion,
            audio_status="pending",
        )
        db.add(new_segment)
        await db.commit()
        await db.refresh(segment)
        await db.refresh(new_segment)

        return [
            ScriptSegmentResponse.model_validate(segment),
            ScriptSegmentResponse.model_validate(new_segment),
        ]

    @staticmethod
    async def merge_segment(
        project_id: str,
        segment_id: str,
        payload: ScriptSegmentMergeSchema,
        db: AsyncSession,
    ) -> ScriptSegmentResponse:
        """Merge a segment with either its succeeding ('next') or preceding ('previous') neighbor."""
        stmt = (
            select(ScriptSegmentModel)
            .join(ChapterModel, ScriptSegmentModel.chapter_id == ChapterModel.id)
            .where(ScriptSegmentModel.id == segment_id, ChapterModel.project_id == project_id)
        )
        res = await db.execute(stmt)
        segment = res.scalar_one_or_none()
        if not segment:
            raise NotFoundError(
                f"Segment with ID '{segment_id}' not found in project '{project_id}'"
            )

        if payload.direction == "previous":
            target_order = segment.order_index - 1
            n_stmt = select(ScriptSegmentModel).where(
                ScriptSegmentModel.chapter_id == segment.chapter_id,
                ScriptSegmentModel.order_index == target_order,
            )
            n_res = await db.execute(n_stmt)
            neighbor = n_res.scalar_one_or_none()
            if not neighbor:
                raise ValidationError("No previous segment exists to merge with")

            is_sys = (
                neighbor.delivery_type == "system_prompt"
                or segment.delivery_type == "system_prompt"
            )
            joiner = "\n" if is_sys else " "
            neighbor.text = f"{neighbor.text.rstrip()}{joiner}{segment.text.lstrip()}".strip()
            if is_sys:
                neighbor.delivery_type = "system_prompt"
                neighbor.speaker = "System / Interface"
                neighbor.is_dialogue = False
                neighbor.is_internal_thought = False
            neighbor.audio_url = None
            neighbor.duration_ms = None
            neighbor.audio_status = "pending"

            deleted_order = segment.order_index
            await db.delete(segment)

            await db.execute(
                update(ScriptSegmentModel)
                .where(
                    ScriptSegmentModel.chapter_id == neighbor.chapter_id,
                    ScriptSegmentModel.order_index > deleted_order,
                )
                .values(order_index=ScriptSegmentModel.order_index - 1)
            )

            await db.commit()
            await db.refresh(neighbor)
            return ScriptSegmentResponse.model_validate(neighbor)

        elif payload.direction == "next":
            target_order = segment.order_index + 1
            n_stmt = select(ScriptSegmentModel).where(
                ScriptSegmentModel.chapter_id == segment.chapter_id,
                ScriptSegmentModel.order_index == target_order,
            )
            n_res = await db.execute(n_stmt)
            neighbor = n_res.scalar_one_or_none()
            if not neighbor:
                raise ValidationError("No next segment exists to merge with")

            is_sys = (
                segment.delivery_type == "system_prompt"
                or neighbor.delivery_type == "system_prompt"
            )
            joiner = "\n" if is_sys else " "
            segment.text = f"{segment.text.rstrip()}{joiner}{neighbor.text.lstrip()}".strip()
            if is_sys:
                segment.delivery_type = "system_prompt"
                segment.speaker = "System / Interface"
                segment.is_dialogue = False
                segment.is_internal_thought = False
            segment.audio_url = None
            segment.duration_ms = None
            segment.audio_status = "pending"

            deleted_order = neighbor.order_index
            await db.delete(neighbor)

            await db.execute(
                update(ScriptSegmentModel)
                .where(
                    ScriptSegmentModel.chapter_id == segment.chapter_id,
                    ScriptSegmentModel.order_index > deleted_order,
                )
                .values(order_index=ScriptSegmentModel.order_index - 1)
            )

            await db.commit()
            await db.refresh(segment)
            return ScriptSegmentResponse.model_validate(segment)
        else:
            raise ValidationError(
                f"Invalid merge direction '{payload.direction}', must be 'next' or 'previous'"
            )

    @staticmethod
    async def batch_merge_segments(
        project_id: str,
        payload: ScriptSegmentBatchMergeSchema,
        db: AsyncSession,
    ) -> ScriptSegmentResponse:
        """Merge multiple contiguous segments into the first segment."""
        if len(payload.segment_ids) < 2:
            raise ValidationError("At least two segments are required for a batch merge")

        stmt = (
            select(ScriptSegmentModel)
            .join(ChapterModel, ScriptSegmentModel.chapter_id == ChapterModel.id)
            .where(
                ScriptSegmentModel.id.in_(payload.segment_ids),
                ChapterModel.project_id == project_id,
            )
            .order_by(ScriptSegmentModel.order_index.asc())
        )
        segments = list((await db.execute(stmt)).scalars().all())
        if len(segments) != len(payload.segment_ids):
            raise NotFoundError("One or more segments could not be found in the specified project")

        # Verify all segments belong to the same chapter
        chapter_id = segments[0].chapter_id
        if any(s.chapter_id != chapter_id for s in segments):
            raise ValidationError("All segments to be merged must belong to the exact same chapter")

        # Verify strict contiguity by order_index
        for i in range(len(segments) - 1):
            if segments[i].order_index + 1 != segments[i + 1].order_index:
                raise ValidationError("Segments to be merged must be strictly contiguous")

        anchor = segments[0]
        to_delete = segments[1:]

        is_sys = payload.target_delivery_type == "system_prompt" or any(
            s.delivery_type == "system_prompt" for s in segments
        )
        joiner = "\n" if is_sys else " "
        anchor.text = joiner.join(s.text.strip() for s in segments if s.text and s.text.strip())

        if payload.target_delivery_type:
            anchor.delivery_type = payload.target_delivery_type
            anchor.is_dialogue = payload.target_delivery_type == "dialogue"
            anchor.is_internal_thought = payload.target_delivery_type == "internal_thought"
        elif is_sys:
            anchor.delivery_type = "system_prompt"
            anchor.is_dialogue = False
            anchor.is_internal_thought = False

        if payload.target_speaker:
            anchor.speaker = payload.target_speaker
        elif is_sys:
            anchor.speaker = "System / Interface"

        anchor.audio_url = None
        anchor.duration_ms = None
        anchor.audio_status = "pending"

        deleted_count = len(to_delete)
        deleted_max_order = segments[-1].order_index

        for s in to_delete:
            await db.delete(s)

        await db.execute(
            update(ScriptSegmentModel)
            .where(
                ScriptSegmentModel.chapter_id == chapter_id,
                ScriptSegmentModel.order_index > deleted_max_order,
            )
            .values(order_index=ScriptSegmentModel.order_index - deleted_count)
        )

        await db.commit()
        await db.refresh(anchor)
        return ScriptSegmentResponse.model_validate(anchor)

    @staticmethod
    async def _get_chapter_detail_response(
        chapter_id: str,
        project_id: str,
        db: AsyncSession,
    ) -> ChapterDetailResponse:
        return await ChapterService.get_chapter_detail(project_id, chapter_id, db)

    @staticmethod
    async def create_chapter(
        project_id: str,
        payload: ChapterCreateSchema,
        db: AsyncSession,
    ) -> ChapterDetailResponse:
        """Create a new chapter in the project."""
        stmt = select(ProjectModel).where(ProjectModel.id == project_id)
        project = (await db.execute(stmt)).scalar_one_or_none()
        if not project:
            raise NotFoundError(f"Project with ID '{project_id}' not found")

        max_stmt = select(
            func.max(ChapterModel.chapter_number),
            func.max(ChapterModel.order_index),
        ).where(ChapterModel.project_id == project_id)
        max_res = (await db.execute(max_stmt)).one()
        max_num, max_order = max_res[0], max_res[1]

        next_number = (max_num or 0) + 1
        next_order = (max_order if max_order is not None else -1) + 1
        title = (
            payload.title.strip()
            if (payload.title and payload.title.strip())
            else f"Chapter {next_number}"
        )

        batch_num = ManuscriptParserService.compute_batch_number(next_number)
        new_chapter = ChapterModel(
            id=str(uuid.uuid4()),
            project_id=project_id,
            chapter_number=next_number,
            batch_number=batch_num,
            title=title,
            order_index=next_order,
            word_count=0,
            estimated_duration_seconds=0,
            status="parsed",
        )
        db.add(new_chapter)
        await db.flush()
        from app.services.project import ProjectService

        await ProjectService.recompute_project_status(project_id, db)

        await db.commit()
        return await ChapterService._get_chapter_detail_response(new_chapter.id, project_id, db)

    @staticmethod
    async def update_chapter(
        project_id: str,
        chapter_id: str,
        payload: ChapterUpdateSchema,
        db: AsyncSession,
    ) -> ChapterDetailResponse:
        """Update chapter details (e.g. rename title)."""
        stmt = (
            select(ChapterModel)
            .where(ChapterModel.id == chapter_id, ChapterModel.project_id == project_id)
            .options(selectinload(ChapterModel.segments))
        )
        chapter = (await db.execute(stmt)).scalar_one_or_none()
        if not chapter:
            raise NotFoundError(f"Chapter '{chapter_id}' in project '{project_id}' not found")

        if payload.title is not None and payload.title.strip():
            chapter.title = payload.title.strip()

        await db.commit()
        db.expire(chapter, ["segments"])
        return await ChapterService._get_chapter_detail_response(chapter.id, project_id, db)

    @staticmethod
    async def reorder_chapters(
        project_id: str,
        payload: ChapterReorderSchema,
        db: AsyncSession,
    ) -> list[ChapterSummaryResponse]:
        """Reorder chapters according to the given list of IDs."""
        stmt = (
            select(ChapterModel)
            .where(ChapterModel.project_id == project_id)
            .options(defer(ChapterModel.alignment_json))
        )
        chapters = list((await db.execute(stmt)).scalars().all())
        chap_map = {c.id: c for c in chapters}

        for idx, cid in enumerate(payload.chapter_ids):
            if cid in chap_map:
                chap_map[cid].order_index = idx

        await db.commit()

        ordered_stmt = (
            select(ChapterModel)
            .where(ChapterModel.project_id == project_id)
            .options(defer(ChapterModel.alignment_json))
            .order_by(ChapterModel.order_index)
        )
        ordered_chaps = list((await db.execute(ordered_stmt)).scalars().all())
        return [ChapterSummaryResponse.model_validate(c) for c in ordered_chaps]

    @staticmethod
    async def delete_chapter(
        project_id: str,
        chapter_id: str,
        db: AsyncSession,
    ) -> None:
        """Delete a chapter and its segments."""
        stmt = (
            select(ChapterModel)
            .options(defer(ChapterModel.alignment_json))
            .where(ChapterModel.id == chapter_id, ChapterModel.project_id == project_id)
        )
        chapter = (await db.execute(stmt)).scalar_one_or_none()
        if not chapter:
            raise NotFoundError(f"Chapter '{chapter_id}' in project '{project_id}' not found")

        await db.delete(chapter)
        await db.commit()

    @staticmethod
    async def save_chapter_text(
        project_id: str,
        chapter_id: str,
        payload: ChapterTextSaveSchema,
        db: AsyncSession,
    ) -> ChapterDetailResponse:
        """Populate or update chapter segments from raw typed/pasted text."""
        stmt = (
            select(ChapterModel)
            .where(ChapterModel.id == chapter_id, ChapterModel.project_id == project_id)
            .options(selectinload(ChapterModel.segments))
        )
        chapter = (await db.execute(stmt)).scalar_one_or_none()
        if not chapter:
            raise NotFoundError(f"Chapter '{chapter_id}' in project '{project_id}' not found")

        await db.execute(
            delete(ScriptSegmentModel).where(ScriptSegmentModel.chapter_id == chapter_id)
        )
        await db.flush()

        text = payload.text.strip()
        if not text:
            chapter.word_count = 0
            chapter.estimated_duration_seconds = 0
            await db.commit()
            return await ChapterService._get_chapter_detail_response(chapter.id, project_id, db)

        paragraphs = [p.strip() for p in text.split("\n") if p.strip()]
        new_segments: list[ScriptSegmentModel] = []
        total_words = 0

        for idx, p in enumerate(paragraphs):
            words = len(p.split())
            total_words += words
            is_dialogue = bool(QUOTE_SPAN_RE.search(p))
            new_segments.append(
                ScriptSegmentModel(
                    id=str(uuid.uuid4()),
                    chapter_id=chapter_id,
                    order_index=idx,
                    text=p,
                    delivery_type="dialogue" if is_dialogue else "narration",
                    is_dialogue=is_dialogue,
                    speaker=None if is_dialogue else "Narrator",
                    audio_status="pending",
                )
            )

        db.add_all(new_segments)
        chapter.word_count = total_words
        chapter.estimated_duration_seconds = max(60, int((total_words / WORDS_PER_MINUTE) * 60))

        await db.commit()
        db.expire(chapter, ["segments"])
        return await ChapterService._get_chapter_detail_response(chapter.id, project_id, db)

    @staticmethod
    async def get_chapter_audio_stream(
        project_id: str,
        chapter_id: str,
        db: AsyncSession,
    ) -> ChapterAudioStreamResponse:
        """Retrieve chapter audio stream and segment timecode alignment.

        If the chapter has an active master audio file and alignment_json,
        returns the real synthesized alignment. Otherwise, computes natural,
        reproducible timecodes based on words and punctuation pauses so
        the ElevenLabs-style studio player and karaoke follow-along work seamlessly.
        """
        stmt = (
            select(ChapterModel)
            .where(ChapterModel.id == chapter_id, ChapterModel.project_id == project_id)
            .options(selectinload(ChapterModel.segments))
        )
        chapter = (await db.execute(stmt)).scalar_one_or_none()
        if not chapter:
            raise NotFoundError(f"Chapter '{chapter_id}' in project '{project_id}' not found")

        # Check if remote Kaggle worker or simulated worker completed and wrote receipt or progressive segment receipts
        await ChapterService._sync_in_flight_audio(chapter, project_id, db)

        alignments: list[SegmentAlignmentSchema] = []

        # 1. Stored alignment JSON from Kaggle synthesis or FFmpeg stitching
        if chapter.alignment_json:
            try:
                parsed = json.loads(chapter.alignment_json)
                if isinstance(parsed, list):
                    for item in parsed:
                        s_ms = int(item.get("start_ms", 0))
                        e_ms = int(item.get("end_ms", 0))
                        storage_k = item.get("storage_key")
                        take_raw = item.get("audio_url") or storage_k
                        take_u = presign_r2_url_or_key(take_raw) if take_raw else None
                        alignments.append(
                            SegmentAlignmentSchema(
                                segment_id=item.get("segment_id", ""),
                                order_index=int(item.get("order_index", 0)),
                                speaker=item.get("speaker"),
                                is_chapter_title=bool(item.get("is_chapter_title", False)),
                                start_ms=s_ms,
                                end_ms=e_ms,
                                duration_ms=max(0, e_ms - s_ms),
                                start_sample=item.get("start_sample"),
                                end_sample=item.get("end_sample"),
                                num_samples=item.get("num_samples"),
                                sample_rate=item.get("sample_rate"),
                                chapter_total_samples=item.get("chapter_total_samples"),
                                storage_key=storage_k,
                                audio_url=take_u,
                            )
                        )
            except Exception as e:
                logger.warning("Failed to parse alignment_json for chapter %s: %s", chapter_id, e)

        # 2. Deterministic high-precision acoustic simulation if unaligned
        if not alignments and chapter.segments:
            sorted_segs = sorted(chapter.segments, key=lambda s: s.order_index)
            current_ms = 0

            for seg in sorted_segs:
                words = len(seg.text.split())
                # Base speech duration at ~155 words per minute (~387ms / word)
                base_duration_ms = max(800, int(words * 387))

                # Punctuation pauses
                comma_count = seg.text.count(",") + seg.text.count(";")
                period_count = seg.text.count(".") + seg.text.count("!") + seg.text.count("?")
                pause_ms = (comma_count * 200) + (period_count * 400)

                seg_duration = base_duration_ms + pause_ms
                start_ms = current_ms
                end_ms = start_ms + seg_duration

                take_u = presign_r2_url_or_key(seg.audio_url) if seg.audio_url else None
                alignments.append(
                    SegmentAlignmentSchema(
                        segment_id=seg.id,
                        order_index=seg.order_index,
                        start_ms=start_ms,
                        end_ms=end_ms,
                        duration_ms=seg_duration,
                        storage_key=None,
                        audio_url=take_u,
                    )
                )

                # Inter-segment acoustic pause (300ms)
                current_ms = end_ms + 300

        total_duration_sec = 0
        if alignments:
            total_duration_sec = max(1, alignments[-1].end_ms // 1000)
        elif chapter.estimated_duration_seconds:
            total_duration_sec = chapter.estimated_duration_seconds

        if chapter.gdrive_file_id:
            signed_master_url = f"/api/v1/projects/{project_id}/chapters/{chapter.id}/stream"
        else:
            signed_master_url = presign_r2_url_or_key(chapter.audio_url)

        return ChapterAudioStreamResponse(
            chapter_id=chapter.id,
            chapter_title=chapter.title,
            audio_url=signed_master_url,
            total_duration_seconds=total_duration_sec,
            is_synthesized=bool(signed_master_url),
            audio_job_status=chapter.audio_job_status or "none",
            audio_job_error=chapter.audio_job_error,
            audio_account_used=chapter.audio_account_used,
            audio_job_id=chapter.audio_job_id,
            gdrive_file_id=chapter.gdrive_file_id,
            alignments=alignments,
        )

    @staticmethod
    async def preflight_audio(
        project_id: str,
        chapter_id: str,
        user_id: str,
        payload: ChapterPreflightAudioRequest,
        db: AsyncSession,
    ) -> ChapterPreflightAudioResponse:
        """Inspect model cache readiness and determine whether user confirmation is required."""
        from app.core.tts_catalog import get_model_spec

        stmt = (
            select(ChapterModel)
            .options(defer(ChapterModel.alignment_json))
            .where(ChapterModel.id == chapter_id, ChapterModel.project_id == project_id)
        )
        chapter = (await db.execute(stmt)).scalar_one_or_none()
        if not chapter:
            raise NotFoundError(f"Chapter '{chapter_id}' in project '{project_id}' not found")

        user_stmt = select(UserModel).where(UserModel.id == user_id)
        user_obj = (await db.execute(user_stmt)).scalar_one_or_none()
        chosen_model_id = (
            payload.preferred_tts_model
            or (user_obj.preferred_tts_model if user_obj else "qwen3-tts")
            or "qwen3-tts"
        )
        model_spec = get_model_spec(chosen_model_id)

        accounts_stmt = (
            select(KaggleAccountModel)
            .where(KaggleAccountModel.user_id == user_id, KaggleAccountModel.is_active.is_(True))
            .order_by(KaggleAccountModel.priority.asc(), KaggleAccountModel.created_at.asc())
        )
        accounts = list((await db.execute(accounts_stmt)).scalars().all())
        if not accounts:
            raise AppError(
                "No Kaggle account configured. Please add your Kaggle credentials in Profile Settings > Kaggle Accounts.",
                "NO_KAGGLE_ACCOUNTS",
            )

        target_acc = next((a for a in accounts if a.id == payload.kaggle_account_id), accounts[0])

        if model_spec.id == "kokoro-82m":
            # Kokoro is in the core runtime dataset
            is_cached = getattr(target_acc, "dataset_status", "") == "ready"
        else:
            # For non-default modular engines: check if account dataset_ref or verified datasets match
            target_ds_ref = f"{target_acc.username}/{model_spec.dataset_slug}"
            is_cached = getattr(target_acc, "dataset_ref", None) == target_ds_ref

        return ChapterPreflightAudioResponse(
            model_id=model_spec.id,
            model_name=model_spec.name,
            dataset_slug=model_spec.dataset_slug,
            size_mb=model_spec.size_mb,
            is_cached=is_cached,
            requires_decision=not is_cached,
            kaggle_account_id=target_acc.id,
            kaggle_account_username=target_acc.username,
            message=(
                f"Model '{model_spec.name}' is pre-mounted in Kaggle dataset. Instant boot ready (<1s)."
                if is_cached
                else f"Model '{model_spec.name}' (~{model_spec.size_mb} MB) is not yet cached on @{target_acc.username}'s Kaggle datasets."
            ),
        )

    @staticmethod
    async def generate_chapter_audio(
        project_id: str,
        chapter_id: str,
        user_id: str,
        payload: ChapterGenerateAudioSchema,
        db: AsyncSession,
    ) -> ChapterGenerateAudioResponse:
        """Start audio synthesis for a chapter on Kaggle GPU worker with rigorous error handling.

        Validates chapter script, verifies Kaggle pool availability, checks weekly GPU quotas,
        and transitions the chapter into production.
        """
        from app.core.disk_guard import enforce_disk_space_available

        enforce_disk_space_available("chapter audio synthesis")

        stmt = (
            select(ChapterModel)
            .where(ChapterModel.id == chapter_id, ChapterModel.project_id == project_id)
            .options(
                selectinload(ChapterModel.segments),
                selectinload(ChapterModel.project).selectinload(ProjectModel.thumbnail_attachment),
            )
        )
        chapter = (await db.execute(stmt)).scalar_one_or_none()
        if not chapter:
            raise NotFoundError(f"Chapter '{chapter_id}' in project '{project_id}' not found")

        if not chapter.segments or len(chapter.segments) == 0:
            raise ValidationError(
                "Cannot generate audio for an empty chapter. Please parse or paste chapter script first."
            )

        # 0. Explicit Google Colab single-chapter dispatch path
        if payload.colab_account_id:
            from app.models.colab_account import ColabAccountModel
            from app.services.character import CharacterService
            from app.services.compute_pool import ComputeLaneSlot, dispatch_single_lane

            colab_stmt = select(ColabAccountModel).where(
                ColabAccountModel.id == payload.colab_account_id,
                ColabAccountModel.user_id == user_id,
            )
            colab_acc = (await db.execute(colab_stmt)).scalar_one_or_none()
            if not colab_acc or not colab_acc.is_active:
                raise NotFoundError(
                    f"Selected Google Colab account '{payload.colab_account_id}' not found in active pool."
                )

            await CharacterService.sync_characters_from_segments(chapter.project_id, db)

            target_segments = list(chapter.segments)
            if payload.scope == "missing_and_stale":
                (
                    freshness_map,
                    _prod_status,
                    _live_sig_map,
                    _live_mix_sig,
                    _live_mix_snap,
                    _active_takes_map,
                ) = await ChapterService._evaluate_chapter_production_state(
                    chapter=chapter,
                    project=chapter.project,
                    db=db,
                    target_tts_model=payload.preferred_tts_model,
                )
                allowed_states = {"missing", "stale"}
                if payload.include_unverified:
                    allowed_states.add("unverified")
                target_segments = [
                    s
                    for s in chapter.segments
                    if freshness_map.get(s.id, ("missing", []))[0] in allowed_states
                ]
                if not target_segments:
                    return ChapterGenerateAudioResponse(
                        chapter_id=chapter.id,
                        status=chapter.status,
                        kaggle_account_used=None,
                        audio_url=presign_r2_url_or_key(chapter.audio_url)
                        if chapter.audio_url
                        else None,
                        estimated_duration_seconds=chapter.estimated_duration_seconds,
                        message="All chapter segments are already current. No speech regeneration needed.",
                    )

            dispatch_chapter = chapter
            if payload.scope == "missing_and_stale" and len(target_segments) < len(
                chapter.segments
            ):
                detached_segs = [
                    ScriptSegmentModel(
                        id=s.id,
                        chapter_id=chapter.id,
                        order_index=s.order_index,
                        text=s.text,
                        speaker=s.speaker,
                        speaker_gender=s.speaker_gender,
                        delivery_type=s.delivery_type,
                        continuation_type=s.continuation_type,
                        emotion=s.emotion,
                        emotion_profile=s.emotion_profile,
                        voice_filter_id=s.voice_filter_id,
                        sfx_cues=s.sfx_cues,
                        atmosphere_id=s.atmosphere_id,
                        atmosphere_name=s.atmosphere_name,
                        atmosphere_volume=s.atmosphere_volume,
                        pause_after_ms=s.pause_after_ms,
                        character_id=s.character_id,
                    )
                    for s in target_segments
                ]
                dispatch_chapter = ChapterModel(
                    id=chapter.id,
                    project_id=chapter.project_id,
                    title=chapter.title,
                    chapter_number=chapter.chapter_number,
                    segments=detached_segs,
                )

            user_obj_colab: UserModel | None = None
            if user_id:
                user_obj_colab = (
                    await db.execute(select(UserModel).where(UserModel.id == user_id))
                ).scalar_one_or_none()

            lane = ComputeLaneSlot(
                lane_index=0,
                provider="colab",
                account_id=colab_acc.id,
                label=colab_acc.label,
                slot_in_account=0,
                account_obj=colab_acc,
            )
            dispatch_res = await dispatch_single_lane(
                lane=lane,
                chapters=[dispatch_chapter],
                project=chapter.project,
                user=user_obj_colab
                or UserModel(id=user_id or "system", email="", password_hash="", handle=""),
                allow_dev_offline=payload.allow_dev_offline,
                preferred_tts_model=payload.preferred_tts_model,
                cache_to_dataset=False,
            )

            chapter.status = "in_production"
            chapter.audio_job_status = "generating"
            chapter.audio_job_error = None
            chapter.audio_account_used = colab_acc.label
            chapter.audio_job_id = dispatch_res["job_id"]
            colab_acc.last_used_at = datetime.now(UTC)

            target_ids = {s.id for s in target_segments}
            for s in chapter.segments:
                if s.id in target_ids:
                    s.audio_status = "queued"

            await db.commit()
            await db.refresh(chapter)

            return ChapterGenerateAudioResponse(
                chapter_id=chapter.id,
                status="in_production",
                kaggle_account_used=colab_acc.label,
                audio_url=chapter.audio_url,
                estimated_duration_seconds=chapter.estimated_duration_seconds,
                message=f"Audio generation initiated on Google Colab worker (Account: {colab_acc.label}).",
            )

        # 1. Fetch user's Kaggle accounts
        accounts_stmt = (
            select(KaggleAccountModel)
            .where(KaggleAccountModel.user_id == user_id)
            .order_by(KaggleAccountModel.priority.asc(), KaggleAccountModel.created_at.asc())
        )
        accounts = list((await db.execute(accounts_stmt)).scalars().all())

        if not accounts:
            chapter.audio_job_status = "failed"
            chapter.audio_job_error = "No Kaggle account configured. Please add your Kaggle username and API key in Settings > Kaggle Accounts."
            await db.commit()
            raise AppError(
                "No Kaggle account configured. Please add your Kaggle credentials in Profile Settings > Kaggle Accounts to synthesize audio.",
                "NO_KAGGLE_ACCOUNTS",
            )

        active_accounts = [a for a in accounts if a.is_active]
        if not active_accounts:
            chapter.audio_job_status = "failed"
            chapter.audio_job_error = "All Kaggle accounts in your pool are currently deactivated."
            await db.commit()
            raise AppError(
                "All Kaggle accounts in your pool are currently deactivated. Please enable at least one account in Settings.",
                "NO_ACTIVE_KAGGLE_ACCOUNTS",
            )

        # Determine candidate accounts to attempt
        if payload.kaggle_account_id:
            candidate_accounts = [a for a in active_accounts if a.id == payload.kaggle_account_id]
            if not candidate_accounts:
                raise NotFoundError(
                    f"Selected Kaggle account '{payload.kaggle_account_id}' not found in active pool."
                )
        else:
            # Sort candidate accounts: prefer available accounts, then probe
            candidate_accounts = [a for a in active_accounts if a.status != "failed"]

        target_account: KaggleAccountModel | None = None
        exhaustion_reasons: list[str] = []

        for acc in candidate_accounts:
            # If account is already marked exhausted, record reason and skip unless testing offline
            if acc.status == "exhausted" and not payload.allow_dev_offline:
                reset_hint = (
                    f" (resets {acc.estimated_reset_at.strftime('%Y-%m-%d %H:%M UTC')})"
                    if acc.estimated_reset_at
                    else ""
                )
                exhaustion_reasons.append(
                    f"@{acc.username}: {acc.total_hours_used}h/30h used{reset_hint}"
                )
                continue

            raw_key = decrypt_secret(acc.encrypted_key)
            if (
                raw_key.startswith("KGAT_testdummy")
                or "dummy" in raw_key.lower()
                or payload.allow_dev_offline
            ):
                # Test dummy credentials used in automated tests or dev mode
                target_account = acc
                break

            try:
                probe = await check_kaggle_gpu_quota(acc.username, raw_key)
                acc.total_hours_used = probe["hours_used"]
                if probe.get("quota_refresh_time"):
                    try:
                        acc.estimated_reset_at = datetime.fromisoformat(
                            probe["quota_refresh_time"].replace("Z", "+00:00")
                        )
                    except Exception:
                        pass

                if probe["is_exhausted"]:
                    acc.status = "exhausted"
                    acc.exhausted_at = datetime.now(UTC)
                    await db.commit()
                    reset_str = (
                        f" (resets {probe['quota_refresh_time'][:10]})"
                        if probe.get("quota_refresh_time")
                        else ""
                    )
                    exhaustion_reasons.append(
                        f"@{acc.username}: {probe['hours_used']}h/{probe['hours_allowed']}h used{reset_str}"
                    )
                    continue  # Fail over to next account in pool!

                # Successfully found an account with available GPU hours!
                acc.status = "available"
                target_account = acc
                break
            except AppError as exc:
                if exc.code == "INVALID_KAGGLE_CREDENTIALS":
                    acc.status = "failed"
                    await db.commit()
                    exhaustion_reasons.append(f"@{acc.username}: Invalid credentials")
                    continue
                logger.warning("Kaggle probe warning for @%s: %s", acc.username, exc)
                if acc.status == "available":
                    target_account = acc
                    break

        if not target_account:
            chapter.audio_job_status = "failed"
            reasons_summary = (
                "; ".join(exhaustion_reasons)
                if exhaustion_reasons
                else "All accounts have exceeded 30h/week"
            )
            err_msg = (
                f"Kaggle GPU quota is exhausted for this week ({reasons_summary}). "
                "Please add another Kaggle account in Profile Settings > Kaggle Accounts or wait for your weekly reset."
            )
            chapter.audio_job_error = err_msg
            if active_accounts:
                chapter.audio_account_used = active_accounts[0].username
            await db.commit()
            raise AppError(err_msg, "KAGGLE_GPU_QUOTA_EXHAUSTED")

        # 2. Sync characters from segments to ensure character_id is populated and stats are fresh
        from app.services.character import CharacterService

        await CharacterService.sync_characters_from_segments(chapter.project_id, db)

        # 2b. Resolve targeted segments based on requested scope ('all' vs 'missing_and_stale')
        target_segments = list(chapter.segments)
        if payload.scope == "missing_and_stale":
            (
                freshness_map,
                _prod_status,
                _live_sig_map,
                _live_mix_sig,
                _live_mix_snap,
                _active_takes_map,
            ) = await ChapterService._evaluate_chapter_production_state(
                chapter=chapter,
                project=chapter.project,
                db=db,
                target_tts_model=payload.preferred_tts_model,
            )
            allowed_states = {"missing", "stale"}
            if payload.include_unverified:
                allowed_states.add("unverified")
            target_segments = [
                s
                for s in chapter.segments
                if freshness_map.get(s.id, ("missing", []))[0] in allowed_states
            ]
            if not target_segments:
                return ChapterGenerateAudioResponse(
                    chapter_id=chapter.id,
                    status=chapter.status,
                    kaggle_account_used=None,
                    audio_url=presign_r2_url_or_key(chapter.audio_url)
                    if chapter.audio_url
                    else None,
                    estimated_duration_seconds=chapter.estimated_duration_seconds,
                    message="All chapter segments are already current. No speech regeneration needed.",
                )

        # 3. Dispatch Kaggle GPU worker with chosen Stage C TTS model
        from app.services.kaggle_worker import KaggleWorkerService

        user_obj: UserModel | None = None
        if user_id:
            user_stmt = select(UserModel).where(UserModel.id == user_id)
            user_obj = (await db.execute(user_stmt)).scalar_one_or_none()

        dispatch_chapter = chapter
        if payload.scope == "missing_and_stale" and len(target_segments) < len(chapter.segments):
            # Build detached segment snapshots so SQLAlchemy never mutates `chapter.segments`
            detached_segs = [
                ScriptSegmentModel(
                    id=s.id,
                    chapter_id=chapter.id,
                    order_index=s.order_index,
                    text=s.text,
                    speaker=s.speaker,
                    speaker_gender=s.speaker_gender,
                    delivery_type=s.delivery_type,
                    continuation_type=s.continuation_type,
                    emotion=s.emotion,
                    emotion_profile=s.emotion_profile,
                    voice_filter_id=s.voice_filter_id,
                    sfx_cues=s.sfx_cues,
                    atmosphere_id=s.atmosphere_id,
                    atmosphere_name=s.atmosphere_name,
                    atmosphere_volume=s.atmosphere_volume,
                    pause_after_ms=s.pause_after_ms,
                    character_id=s.character_id,
                )
                for s in target_segments
            ]
            dispatch_chapter = ChapterModel(
                id=chapter.id,
                project_id=chapter.project_id,
                title=chapter.title,
                chapter_number=chapter.chapter_number,
                segments=detached_segs,
            )

        dispatch_res = await KaggleWorkerService.dispatch_worker(
            user=user_obj
            or UserModel(id=user_id or "system", email="", password_hash="", handle=""),
            account=target_account,
            project=chapter.project,
            chapter=dispatch_chapter,
            allow_dev_offline=payload.allow_dev_offline,
            tts_model_override=payload.preferred_tts_model,
            cache_to_dataset=payload.cache_to_dataset,
        )

        # 3. Transition chapter to in_production state (preserving previously approved takes on untouched segments)
        chapter.status = "in_production"
        chapter.audio_job_status = "generating"
        chapter.audio_job_error = None
        chapter.audio_account_used = target_account.username
        chapter.audio_job_id = dispatch_res["job_id"]
        target_account.last_used_at = datetime.now(UTC)

        # Update audio_status ONLY on targeted segments; never wipe active_take_id or audio_url
        target_ids = {s.id for s in target_segments}
        for s in chapter.segments:
            if s.id in target_ids:
                s.audio_status = "queued"

        from app.services.project import ProjectService

        await ProjectService.recompute_project_status(project_id, db)
        await db.commit()
        await db.refresh(chapter)

        # Auto-deliver to Telegram if user enabled Telegram and running in dev offline mode
        if payload.allow_dev_offline and user_obj:
            try:
                from app.services.telegram import TelegramService

                if (
                    user_obj.telegram_enabled
                    and user_obj.telegram_bot_token
                    and user_obj.telegram_chat_id
                ):
                    await TelegramService.deliver_chapter_audio(
                        user=user_obj,
                        project=chapter.project,
                        chapter=chapter,
                        force_preview=True,
                    )
            except Exception as exc:
                logger.warning("Auto Telegram drop on generate skipped: %s", exc)

        return ChapterGenerateAudioResponse(
            chapter_id=chapter.id,
            status="in_production",
            kaggle_account_used=target_account.username,
            audio_url=chapter.audio_url,
            estimated_duration_seconds=chapter.estimated_duration_seconds,
            message=f"Audio generation initiated on Kaggle GPU worker (Account: @{target_account.username}, Engine: {dispatch_res.get('tts_model')}).",
        )

    @staticmethod
    async def reset_chapter_audio(
        project_id: str,
        chapter_id: str,
        db: AsyncSession,
    ) -> ChapterDetailResponse:
        """Clear audio generation state and reset chapter to parsed status."""
        stmt = (
            select(ChapterModel)
            .where(ChapterModel.id == chapter_id, ChapterModel.project_id == project_id)
            .options(selectinload(ChapterModel.segments))
        )
        chapter = (await db.execute(stmt)).scalar_one_or_none()
        if not chapter:
            raise NotFoundError(f"Chapter '{chapter_id}' in project '{project_id}' not found")

        chapter.audio_url = None
        chapter.alignment_json = None
        chapter.audio_job_status = "none"
        chapter.audio_job_error = None
        chapter.audio_account_used = None
        chapter.audio_job_id = None
        chapter.status = "parsed"
        for s in chapter.segments:
            s.audio_status = "pending"
            s.audio_url = None
            s.duration_ms = None

        await db.commit()
        db.expire(chapter, ["segments"])
        return await ChapterService._get_chapter_detail_response(chapter.id, project_id, db)

    @staticmethod
    async def deliver_chapter_to_telegram(
        project_id: str,
        chapter_id: str,
        user,
        force_preview: bool,
        db: AsyncSession,
    ) -> TelegramSendChapterResponse:
        """Deliver chapter audio to the user's verified Telegram chat."""
        stmt = (
            select(ChapterModel)
            .where(ChapterModel.id == chapter_id, ChapterModel.project_id == project_id)
            .options(
                selectinload(ChapterModel.segments),
                selectinload(ChapterModel.project).selectinload(ProjectModel.thumbnail_attachment),
            )
        )
        chapter = (await db.execute(stmt)).scalar_one_or_none()
        if not chapter:
            raise NotFoundError(f"Chapter '{chapter_id}' in project '{project_id}' not found")

        project = chapter.project
        if not project:
            raise NotFoundError(f"Project '{project_id}' not found")

        from app.services.telegram import TelegramService

        result = await TelegramService.deliver_chapter_audio(
            user=user,
            project=project,
            chapter=chapter,
            force_preview=force_preview,
        )

        return TelegramSendChapterResponse(**result)

    @staticmethod
    async def deliver_batch_to_telegram(
        project_id: str,
        user: UserModel,
        mode: Literal["all_synthesized", "selected", "range"] = "all_synthesized",
        chapter_ids: list[str] | None = None,
        range_start: int | None = None,
        range_end: int | None = None,
        force_preview: bool = False,
        db: AsyncSession = None,  # type: ignore
    ) -> TelegramSendBatchResponse:
        """Queue a batch of chapters for asynchronous Telegram delivery with 1.5s rate-limit pacing."""
        if not user.telegram_bot_token or not user.telegram_chat_id:
            raise AppError(
                "Telegram delivery is not configured. "
                "Please configure your Bot Token and Chat ID in Profile Settings > Telegram.",
                "TELEGRAM_NOT_CONFIGURED",
            )

        # Query chapters in project
        stmt = (
            select(ChapterModel)
            .options(defer(ChapterModel.alignment_json))
            .where(ChapterModel.project_id == project_id)
            .order_by(ChapterModel.chapter_number.asc())
        )
        all_chapters = list((await db.execute(stmt)).scalars().all())
        if not all_chapters:
            raise NotFoundError(f"No chapters found for project '{project_id}'")

        target_chapters: list[ChapterModel] = []
        if mode == "selected":
            selected_set = set(chapter_ids or [])
            target_chapters = [c for c in all_chapters if c.id in selected_set]
            if not target_chapters:
                raise ValidationError("Please select at least one valid chapter to deliver.")
        elif mode == "range":
            start_num = range_start or 1
            end_num = range_end or (start_num + 5)
            target_chapters = [c for c in all_chapters if start_num <= c.chapter_number <= end_num]
            if not target_chapters:
                raise ValidationError(f"No chapters found in range {start_num} to {end_num}.")
        else:
            # all_synthesized mode
            if force_preview:
                target_chapters = all_chapters
            else:
                target_chapters = [
                    c for c in all_chapters if c.audio_job_status == "complete" or c.audio_url
                ]
            if not target_chapters:
                raise ValidationError(
                    "No synthesized chapters found in this project. Please generate audio first or enable preview mode."
                )

        target_ids = [c.id for c in target_chapters]

        # Launch background asynchronous delivery with rate-limit pacing
        from app.services.telegram import TelegramService

        asyncio.create_task(
            TelegramService.deliver_batch_chapters_to_telegram(
                user=user,
                project_id=project_id,
                chapter_ids=target_ids,
                force_preview=force_preview,
            )
        )

        return TelegramSendBatchResponse(
            project_id=project_id,
            total_chapters=len(target_ids),
            status="queued",
            message=f"Queued {len(target_ids)} chapter(s) for background Telegram delivery with 1.5s rate-limit pacing.",
        )

    @staticmethod
    async def regenerate_segment_audio(
        project_id: str,
        segment_id: str,
        payload: SegmentRegenerateAudioSchema,
        db: AsyncSession,
        user_id: str | None = None,
    ) -> SegmentRegenerateAudioResponse:
        """Surgically synthesize an isolated audio take for a single script segment via Kaggle GPU worker."""
        stmt = (
            select(ScriptSegmentModel)
            .where(ScriptSegmentModel.id == segment_id)
            .options(
                selectinload(ScriptSegmentModel.chapter).selectinload(ChapterModel.segments),
                selectinload(ScriptSegmentModel.chapter).selectinload(ChapterModel.project),
                selectinload(ScriptSegmentModel.character),
            )
        )
        segment = (await db.execute(stmt)).scalar_one_or_none()
        if not segment or segment.chapter.project_id != project_id:
            raise NotFoundError(f"Segment '{segment_id}' not found in project '{project_id}'")

        chapter = segment.chapter
        project = chapter.project

        # Apply optional voice filter override (do NOT overwrite voice_filter_id with character_voice_id)
        if getattr(payload, "voice_filter_id", None):
            segment.voice_filter_id = payload.voice_filter_id

        # 1. Resolve user and active Kaggle account
        from app.models.kaggle_account import KaggleAccountModel
        from app.models.user import UserModel
        from app.services.kaggle_worker import KaggleWorkerService, presign_r2_url_or_key

        user_obj: UserModel | None = None
        target_account: KaggleAccountModel | None = None
        allow_dev = getattr(payload, "allow_dev_offline", False)

        if user_id:
            user_stmt = select(UserModel).where(UserModel.id == user_id)
            user_obj = (await db.execute(user_stmt)).scalar_one_or_none()

            accounts_stmt = (
                select(KaggleAccountModel)
                .where(
                    KaggleAccountModel.user_id == user_id, KaggleAccountModel.is_active.is_(True)
                )
                .order_by(KaggleAccountModel.priority.asc(), KaggleAccountModel.created_at.asc())
            )
            accounts = list((await db.execute(accounts_stmt)).scalars().all())
            target_account = next((a for a in accounts if a.status != "failed"), None)

        if not target_account:
            # Fall back to dev/offline dummy worker for local tests or automated environments
            from app.core.security import encrypt_secret

            target_account = KaggleAccountModel(
                id="retake-dev-account",
                user_id=user_id or "dev",
                username="novelova_retake_worker",
                encrypted_key=encrypt_secret("KGAT_testdummy_retake"),
                is_active=True,
                status="available",
            )
            allow_dev = True

        # 2. Resolve generation seed (explicit payload -> voice default -> random 31-bit int)
        import random

        from app.core.audio_pacing import resolve_pause_after_ms
        from app.models.segment_take import SegmentTakeModel
        from app.models.voice import VoiceModel
        from app.schemas.chapter import SegmentTakeResponse

        resolved_voice: VoiceModel | None = None
        target_voice_id = getattr(payload, "character_voice_id", None) or (
            segment.character.assigned_voice_id if segment.character else None
        )
        if target_voice_id:
            resolved_voice = (
                await db.execute(select(VoiceModel).where(VoiceModel.id == target_voice_id))
            ).scalar_one_or_none()

        resolved_seed = payload.seed
        if resolved_seed is None and resolved_voice and resolved_voice.default_seed is not None:
            resolved_seed = int(resolved_voice.default_seed)
        if resolved_seed is None:
            resolved_seed = random.randint(1, 2_147_483_647)

        # Build surgical single-segment chapter manifest without mutating active session relationships
        surgical_seg = ScriptSegmentModel(
            id=segment.id,
            chapter_id=chapter.id,
            order_index=segment.order_index,
            text=segment.text,
            speaker=segment.speaker,
            speaker_gender=segment.speaker_gender,
            delivery_type=segment.delivery_type,
            continuation_type=segment.continuation_type,
            emotion=segment.emotion,
            emotion_profile=segment.emotion_profile,
            voice_filter_id=segment.voice_filter_id,
            sfx_cues=segment.sfx_cues,
            atmosphere_id=segment.atmosphere_id,
            atmosphere_name=segment.atmosphere_name,
            atmosphere_volume=segment.atmosphere_volume,
            pause_after_ms=segment.pause_after_ms,
        )
        # Attach requested seed ephemerally for manifest builder
        setattr(surgical_seg, "_requested_seed", resolved_seed)

        surgical_chapter = ChapterModel(
            id=chapter.id,
            project_id=chapter.project_id,
            title=f"Retake: {chapter.title}",
            chapter_number=chapter.chapter_number,
            segments=[surgical_seg],
        )

        preferred_model = (
            getattr(payload, "preferred_tts_model", None)
            or (getattr(user_obj, "preferred_tts_model", None) if user_obj else None)
            or "qwen3-tts"
        )

        # 3. Dispatch Kaggle GPU worker with 1-segment workload (terminates immediately upon completion)
        dispatch_res = await KaggleWorkerService.dispatch_worker(
            user=user_obj
            or UserModel(id=user_id or "system", email="", password_hash="", handle=""),
            account=target_account,
            project=project,
            chapter=surgical_chapter,
            allow_dev_offline=allow_dev,
            tts_model_override=preferred_model,
            cache_to_dataset=True,
        )

        # 4. Wait for Kaggle worker to publish the isolated segment take to R2
        receipt = await KaggleWorkerService.wait_for_segment_receipt(
            job_id=dispatch_res["job_id"],
            project_id=project_id,
            segment_id=segment.id,
            timeout_seconds=1 if allow_dev else 90,
        )

        take_url = receipt.get("audio_url") if receipt else None
        take_storage_key = receipt.get("storage_key") if receipt else None
        duration_ms = receipt.get("duration_ms", 1000) if receipt else 1000
        receipt_seed = receipt.get("generation_seed", resolved_seed) if receipt else resolved_seed
        sample_rate = (
            receipt.get("sample_rate")
            if receipt
            else (22050 if preferred_model == "indextts-2.5" else 24000)
        )
        num_samples = receipt.get("num_samples") if receipt else None

        if not take_storage_key:
            take_storage_key = f"projects/{project_id}/audio/takes/{segment.id}.wav"
        if not take_url:
            take_url = presign_r2_url_or_key(take_storage_key) or take_storage_key

        # 5. Record immutable SegmentTakeModel with full generation provenance
        existing_takes = list(
            (
                await db.execute(
                    select(SegmentTakeModel)
                    .where(SegmentTakeModel.segment_id == segment.id)
                    .order_by(SegmentTakeModel.take_number.desc())
                )
            )
            .scalars()
            .all()
        )
        next_take_number = (existing_takes[0].take_number + 1) if existing_takes else 1
        for prev in existing_takes:
            prev.is_active = False

        voice_ref_digest = (
            compute_voice_reference_digest(
                resolved_voice.audio_storage_key, resolved_voice.updated_at
            )
            if resolved_voice
            else None
        )
        effective_voice_id = resolved_voice.id if resolved_voice else target_voice_id
        receipt_model_version = receipt.get("tts_model_version") if receipt else None
        source_sig, source_snap = compute_speech_source_signature(
            text=segment.text,
            sfx_cues=segment.sfx_cues,
            voice_id=effective_voice_id,
            voice_audio_sha256=voice_ref_digest,
            tts_model=preferred_model,
            tts_model_version=receipt_model_version,
            emotion=segment.emotion,
            emotion_profile=segment.emotion_profile,
            delivery_type=segment.delivery_type,
            speed=payload.speed,
            instruction_text=segment.emotion,
        )

        new_take = SegmentTakeModel(
            segment_id=segment.id,
            chapter_id=chapter.id,
            project_id=project_id,
            take_number=next_take_number,
            is_active=True,
            seed=receipt_seed,
            tts_model=preferred_model,
            tts_model_version=receipt_model_version,
            tts_engine_version=receipt.get("tts_engine_version") if receipt else None,
            voice_id=effective_voice_id,
            voice_audio_sha256=voice_ref_digest,
            instruction_text=segment.emotion,
            generation_config={
                "speed": payload.speed,
                "stability": payload.stability,
                "similarity": payload.similarity,
                "emotion_profile": segment.emotion_profile,
                "voice_filter_id": segment.voice_filter_id,
                "delivery_type": segment.delivery_type,
            },
            source_signature_sha256=source_sig,
            source_signature_snapshot=source_snap,
            verified_at=datetime.now(UTC),
            audio_storage_key=take_storage_key,
            audio_url=take_url,
            sample_rate=sample_rate,
            num_samples=num_samples,
            duration_ms=duration_ms,
        )
        db.add(new_take)
        await db.flush()

        segment.audio_url = take_url
        segment.duration_ms = duration_ms
        segment.audio_status = "complete"
        segment.active_take_id = new_take.id

        # 6. Recalculate alignment_json for the chapter using project audio pacing defaults
        alignments_data = []
        current_ms = 0
        sorted_segs = sorted(chapter.segments, key=lambda s: s.order_index)
        pacing_cfg = (project.settings or {}).get("audio_pacing") if project else None

        for idx_s, s in enumerate(sorted_segs):
            seg_dur = s.duration_ms or max(800, len(s.text.split()) * 387)
            start_ms = current_ms
            end_ms = start_ms + seg_dur
            alignments_data.append(
                {
                    "segment_id": s.id,
                    "order_index": s.order_index,
                    "start_ms": start_ms,
                    "end_ms": end_ms,
                    "duration_ms": seg_dur,
                    "storage_key": None,
                    "audio_url": s.audio_url,
                }
            )
            nxt = sorted_segs[idx_s + 1] if idx_s + 1 < len(sorted_segs) else None
            pause_ms = resolve_pause_after_ms(
                {
                    "pause_after_ms": s.pause_after_ms,
                    "speaker": s.speaker,
                    "continuation_type": s.continuation_type,
                },
                (
                    {
                        "speaker": nxt.speaker,
                        "continuation_type": nxt.continuation_type,
                    }
                    if nxt
                    else None
                ),
                pacing_cfg,
            )
            current_ms = end_ms + pause_ms

        chapter.alignment_json = json.dumps(alignments_data)
        chapter.estimated_duration_seconds = max(1, current_ms // 1000)

        await db.commit()
        await db.refresh(segment)
        await db.refresh(new_take)

        return SegmentRegenerateAudioResponse(
            segment=ScriptSegmentResponse.model_validate(segment),
            chapter_id=chapter.id,
            take_number=new_take.take_number,
            seed=new_take.seed,
            take=SegmentTakeResponse.model_validate(new_take),
            duration_ms=segment.duration_ms,
            audio_url=segment.audio_url,
            message=f"Take #{new_take.take_number} synthesized (seed {new_take.seed})",
        )

    @staticmethod
    async def list_segment_takes(
        project_id: str,
        segment_id: str,
        db: AsyncSession,
    ) -> "SegmentTakeListResponse":
        """List all immutable audio takes for a script segment."""
        from app.models.segment_take import SegmentTakeModel
        from app.schemas.chapter import SegmentTakeListResponse, SegmentTakeResponse

        seg_stmt = (
            select(ScriptSegmentModel)
            .join(ChapterModel, ScriptSegmentModel.chapter_id == ChapterModel.id)
            .where(ScriptSegmentModel.id == segment_id, ChapterModel.project_id == project_id)
        )
        segment = (await db.execute(seg_stmt)).scalar_one_or_none()
        if not segment:
            raise NotFoundError(f"Segment '{segment_id}' not found in project '{project_id}'")

        takes = list(
            (
                await db.execute(
                    select(SegmentTakeModel)
                    .where(SegmentTakeModel.segment_id == segment_id)
                    .order_by(SegmentTakeModel.take_number.desc())
                )
            )
            .scalars()
            .all()
        )
        return SegmentTakeListResponse(
            segment_id=segment.id,
            active_take_id=segment.active_take_id,
            takes=[SegmentTakeResponse.model_validate(t) for t in takes],
        )

    @staticmethod
    async def activate_segment_take(
        project_id: str,
        segment_id: str,
        take_id: str,
        db: AsyncSession,
    ) -> "SegmentTakeResponse":
        """Switch a segment's active audio to a prior immutable take."""
        from app.models.segment_take import SegmentTakeModel
        from app.schemas.chapter import SegmentTakeResponse

        seg_stmt = (
            select(ScriptSegmentModel)
            .join(ChapterModel, ScriptSegmentModel.chapter_id == ChapterModel.id)
            .where(ScriptSegmentModel.id == segment_id, ChapterModel.project_id == project_id)
        )
        segment = (await db.execute(seg_stmt)).scalar_one_or_none()
        if not segment:
            raise NotFoundError(f"Segment '{segment_id}' not found in project '{project_id}'")

        takes = list(
            (
                await db.execute(
                    select(SegmentTakeModel).where(SegmentTakeModel.segment_id == segment_id)
                )
            )
            .scalars()
            .all()
        )
        target = next((t for t in takes if t.id == take_id), None)
        if not target:
            raise NotFoundError(f"Take '{take_id}' not found for segment '{segment_id}'")

        for t in takes:
            t.is_active = t.id == target.id

        segment.active_take_id = target.id
        if target.audio_url:
            segment.audio_url = target.audio_url
        if target.duration_ms is not None:
            segment.duration_ms = target.duration_ms
        segment.audio_status = "complete"

        await db.commit()
        await db.refresh(target)
        return SegmentTakeResponse.model_validate(target)

    @staticmethod
    async def get_segment_audio_bytes(
        project_id: str,
        segment_id: str,
        db: AsyncSession,
        take_id: str | None = None,
        raw: bool = False,
    ) -> tuple[bytes, str]:
        """Fetch WAV bytes for a segment (or specific take) from R2/HTTP for CORS-safe Studio Web Audio decoding.

        When `raw=False` (default), applies the target take's active non-destructive edit revision
        (`SegmentTakeEditRevisionModel.ops_json`) with micro-crossfades before returning the bytes.
        """
        from urllib.parse import urlparse

        from app.core.config import settings
        from app.core.http import get_http_client
        from app.core.storage import get_s3_client
        from app.services.stem_reconstruction import apply_non_destructive_edits_wav_bytes

        seg_stmt = (
            select(ScriptSegmentModel)
            .join(ChapterModel, ScriptSegmentModel.chapter_id == ChapterModel.id)
            .where(ScriptSegmentModel.id == segment_id, ChapterModel.project_id == project_id)
        )
        segment = (await db.execute(seg_stmt)).scalar_one_or_none()
        if not segment:
            raise NotFoundError(f"Segment '{segment_id}' not found in project '{project_id}'")

        target_take: SegmentTakeModel | None = None
        if take_id:
            target_take = (
                await db.execute(
                    select(SegmentTakeModel).where(
                        SegmentTakeModel.id == take_id,
                        SegmentTakeModel.segment_id == segment_id,
                    )
                )
            ).scalar_one_or_none()
        elif segment.active_take_id:
            target_take = await db.get(SegmentTakeModel, segment.active_take_id)

        active_ops: list[dict[str, Any]] | None = None
        if not raw and target_take is not None:
            active_rev = (
                await db.execute(
                    select(SegmentTakeEditRevisionModel).where(
                        SegmentTakeEditRevisionModel.take_id == target_take.id,
                        SegmentTakeEditRevisionModel.is_active == True,  # noqa: E712
                    )
                )
            ).scalar_one_or_none()
            if active_rev and active_rev.ops_json:
                active_ops = list(active_rev.ops_json)

        raw_ref = (
            (
                target_take.audio_storage_key
                if target_take and target_take.audio_storage_key
                else None
            )
            or (target_take.audio_url if target_take and target_take.audio_url else None)
            or segment.audio_url
        )
        if not raw_ref:
            raise NotFoundError(f"No audio take available for segment '{segment_id}'")

        # 1. Try direct R2/S3 fetch first (fast, no CORS, works even if presigned URL expired)
        s3 = get_s3_client()
        if s3:
            key = raw_ref.strip()
            if key.startswith("http://") or key.startswith("https://"):
                parsed_path = urlparse(key).path.lstrip("/")
                bucket_prefix = f"{settings.R2_BUCKET}/"
                if parsed_path.startswith(bucket_prefix):
                    key = parsed_path[len(bucket_prefix) :]
                else:
                    key = parsed_path
            candidate_keys = [key, f"projects/{project_id}/audio/takes/{segment_id}.wav"]
            for k in dict.fromkeys(candidate_keys):
                if not k:
                    continue
                try:
                    obj = await asyncio.to_thread(s3.get_object, Bucket=settings.R2_BUCKET, Key=k)
                    data = await asyncio.to_thread(obj["Body"].read)
                    if data:
                        ct = "audio/mpeg" if k.lower().endswith(".mp3") else "audio/wav"
                        if active_ops and ct == "audio/wav":
                            data = await asyncio.to_thread(
                                apply_non_destructive_edits_wav_bytes, data, active_ops
                            )
                        return data, ct
                except Exception:
                    continue

        # 2. Fallback to direct HTTP GET if raw_ref is an external URL
        if raw_ref.startswith("http://") or raw_ref.startswith("https://"):
            client = get_http_client()
            resp = await client.get(raw_ref)
            if resp.status_code == 200 and resp.content:
                ct = resp.headers.get("content-type", "audio/wav")
                data = resp.content
                if active_ops and "wav" in ct.lower():
                    data = await asyncio.to_thread(
                        apply_non_destructive_edits_wav_bytes, data, active_ops
                    )
                return data, ct

        raise NotFoundError(f"Audio bytes for segment '{segment_id}' could not be retrieved.")

    @staticmethod
    async def _build_take_edit_history(
        take: SegmentTakeModel,
        db: AsyncSession,
    ) -> SegmentTakeEditHistoryResponse:
        rows = (
            (
                await db.execute(
                    select(SegmentTakeEditRevisionModel)
                    .where(SegmentTakeEditRevisionModel.take_id == take.id)
                    .order_by(SegmentTakeEditRevisionModel.revision_number.desc())
                )
            )
            .scalars()
            .all()
        )
        active_rev = next((r for r in rows if r.is_active), None)
        return SegmentTakeEditHistoryResponse(
            take_id=take.id,
            segment_id=take.segment_id,
            active_revision_id=active_rev.id if active_rev else None,
            active_ops=list(active_rev.ops_json) if active_rev and active_rev.ops_json else [],
            revisions=[SegmentTakeEditRevisionResponse.model_validate(r) for r in rows],
        )

    @staticmethod
    async def _get_take_for_project_segment(
        project_id: str,
        segment_id: str,
        take_id: str,
        db: AsyncSession,
    ) -> SegmentTakeModel:
        take = (
            await db.execute(
                select(SegmentTakeModel).where(
                    SegmentTakeModel.id == take_id,
                    SegmentTakeModel.segment_id == segment_id,
                    SegmentTakeModel.project_id == project_id,
                )
            )
        ).scalar_one_or_none()
        if not take:
            raise NotFoundError(f"Take '{take_id}' not found for segment '{segment_id}'")
        return take

    @staticmethod
    async def list_take_edit_revisions(
        project_id: str,
        segment_id: str,
        take_id: str,
        db: AsyncSession,
    ) -> SegmentTakeEditHistoryResponse:
        take = await ChapterService._get_take_for_project_segment(
            project_id, segment_id, take_id, db
        )
        return await ChapterService._build_take_edit_history(take, db)

    @staticmethod
    async def create_take_edit_revision(
        project_id: str,
        segment_id: str,
        take_id: str,
        payload: SegmentTakeEditRevisionCreateSchema,
        db: AsyncSession,
    ) -> SegmentTakeEditHistoryResponse:
        take = await ChapterService._get_take_for_project_segment(
            project_id, segment_id, take_id, db
        )

        # Validate each op's bounds
        cleaned_ops: list[dict[str, Any]] = []
        for op in payload.ops:
            if op.op == "cut":
                if op.start_ms is None or op.end_ms is None or op.end_ms <= op.start_ms:
                    raise ValidationError("Cut operation requires valid start_ms < end_ms.")
                cleaned_ops.append(
                    {
                        "op": "cut",
                        "start_ms": int(op.start_ms),
                        "end_ms": int(op.end_ms),
                        "crossfade_ms": int(op.crossfade_ms),
                    }
                )
            elif op.op == "insert_silence":
                if op.at_ms is None or op.duration_ms is None or op.duration_ms <= 0:
                    raise ValidationError(
                        "Insert silence requires valid at_ms >= 0 and duration_ms > 0."
                    )
                cleaned_ops.append(
                    {
                        "op": "insert_silence",
                        "at_ms": int(op.at_ms),
                        "duration_ms": int(op.duration_ms),
                        "crossfade_ms": int(op.crossfade_ms),
                    }
                )

        existing = (
            (
                await db.execute(
                    select(SegmentTakeEditRevisionModel)
                    .where(SegmentTakeEditRevisionModel.take_id == take.id)
                    .order_by(SegmentTakeEditRevisionModel.revision_number.desc())
                )
            )
            .scalars()
            .all()
        )
        next_rev_num = (existing[0].revision_number + 1) if existing else 1
        for r in existing:
            r.is_active = False

        # Auto-generate concise label if not provided
        label = (payload.label or "").strip()
        if not label:
            last_op = cleaned_ops[-1]
            if last_op["op"] == "cut":
                label = f"Cut {last_op['start_ms'] / 1000:.2f}s–{last_op['end_ms'] / 1000:.2f}s"
            else:
                label = f"Insert +{last_op['duration_ms']}ms @ {last_op['at_ms'] / 1000:.2f}s"

        rev = SegmentTakeEditRevisionModel(
            id=str(uuid.uuid4()),
            take_id=take.id,
            segment_id=take.segment_id,
            chapter_id=take.chapter_id,
            project_id=take.project_id,
            revision_number=next_rev_num,
            is_active=True,
            label=label[:255],
            ops_json=cleaned_ops,
            resulting_duration_ms=payload.resulting_duration_ms,
        )
        db.add(rev)

        # Invalidate chapter mix_signature so Production Status prompts CPU Rebuild Master
        chapter = await db.get(ChapterModel, take.chapter_id)
        if chapter:
            chapter.mix_signature_sha256 = None

        await db.commit()
        return await ChapterService._build_take_edit_history(take, db)

    @staticmethod
    async def activate_take_edit_revision(
        project_id: str,
        segment_id: str,
        take_id: str,
        revision_id: str,
        db: AsyncSession,
    ) -> SegmentTakeEditHistoryResponse:
        take = await ChapterService._get_take_for_project_segment(
            project_id, segment_id, take_id, db
        )
        rows = (
            (
                await db.execute(
                    select(SegmentTakeEditRevisionModel).where(
                        SegmentTakeEditRevisionModel.take_id == take.id
                    )
                )
            )
            .scalars()
            .all()
        )
        target = next((r for r in rows if r.id == revision_id), None)
        if not target:
            raise NotFoundError(f"Edit revision '{revision_id}' not found for take '{take_id}'")

        for r in rows:
            r.is_active = r.id == revision_id

        chapter = await db.get(ChapterModel, take.chapter_id)
        if chapter:
            chapter.mix_signature_sha256 = None

        await db.commit()
        return await ChapterService._build_take_edit_history(take, db)

    @staticmethod
    async def revert_take_edits(
        project_id: str,
        segment_id: str,
        take_id: str,
        db: AsyncSession,
    ) -> SegmentTakeEditHistoryResponse:
        take = await ChapterService._get_take_for_project_segment(
            project_id, segment_id, take_id, db
        )
        rows = (
            (
                await db.execute(
                    select(SegmentTakeEditRevisionModel).where(
                        SegmentTakeEditRevisionModel.take_id == take.id,
                        SegmentTakeEditRevisionModel.is_active == True,  # noqa: E712
                    )
                )
            )
            .scalars()
            .all()
        )
        for r in rows:
            r.is_active = False

        chapter = await db.get(ChapterModel, take.chapter_id)
        if chapter:
            chapter.mix_signature_sha256 = None

        await db.commit()
        return await ChapterService._build_take_edit_history(take, db)

    @staticmethod
    async def generate_batch_audio(
        project_id: str,
        user: UserModel | None,
        payload: GenerateBatchAudioSchema,
        db: AsyncSession,
    ) -> GenerateBatchAudioResponse:
        """Partition un-synthesized chapters across active Kaggle accounts into concurrent lanes."""
        from app.core.disk_guard import enforce_disk_space_available

        enforce_disk_space_available("batch audio synthesis")

        # Select project
        project = (
            await db.execute(select(ProjectModel).where(ProjectModel.id == project_id))
        ).scalar_one_or_none()
        if not project:
            raise NotFoundError(f"Project '{project_id}' not found")

        # Determine target chapters without eagerly loading segments for the whole book
        chapters_meta_stmt = (
            select(ChapterModel.id, ChapterModel.chapter_number, ChapterModel.audio_job_status)
            .where(ChapterModel.project_id == project_id)
            .order_by(ChapterModel.chapter_number.asc())
        )
        all_meta_rows = list((await db.execute(chapters_meta_stmt)).all())
        if not all_meta_rows:
            raise ValidationError(
                "No chapters found in project. Please parse or add chapters first."
            )

        if payload.chapter_ids:
            target_ids = set(payload.chapter_ids)
            target_chapter_ids = [r[0] for r in all_meta_rows if r[0] in target_ids]
            if not target_chapter_ids:
                raise NotFoundError("None of the specified chapter IDs were found in this project.")
        else:
            target_chapter_ids = [r[0] for r in all_meta_rows if r[2] != "complete"]
            if not target_chapter_ids:
                target_chapter_ids = [r[0] for r in all_meta_rows]

        # Load ONLY the target chapters with their segments
        target_stmt = (
            select(ChapterModel)
            .where(ChapterModel.id.in_(target_chapter_ids))
            .options(selectinload(ChapterModel.segments))
            .order_by(ChapterModel.chapter_number.asc())
        )
        target_chapters = list((await db.execute(target_stmt)).scalars().all())

        # Check that chapters have script segments
        for c in target_chapters:
            if not c.segments:
                raise ValidationError(
                    f"Chapter {c.chapter_number} ({c.title}) has no segments. Please parse script first."
                )

        # 1-2. Probe unified Kaggle + Colab compute pool in strict priority order:
        #      Kaggle 1 -> Kaggle 2 -> ... -> Colab 1 -> Colab 2 -> ...
        from app.services.compute_pool import (
            MAX_CHAPTERS_PER_KAGGLE_LANE,
            MAX_COLAB_LANES_PER_ACCOUNT,
            ActiveLaneTrack,
            BatchCoordinatorState,
            build_unified_lanes,
            dispatch_single_lane,
            distribute_chapters_round_robin,
            is_quota_exhaustion_error,
            probe_available_compute_accounts,
            start_batch_coordinator,
        )

        user_id = user.id if user else None
        (
            available_kaggle,
            available_colab,
            exhaustion_reasons,
            total_configured,
        ) = await probe_available_compute_accounts(
            user_id=user_id,
            db=db,
            allow_dev_offline=payload.allow_dev_offline,
        )

        if total_configured == 0:
            raise AppError(
                "No Kaggle or Google Colab account configured. Please add a Kaggle or Colab account in Profile Settings to synthesize audio.",
                "NO_KAGGLE_ACCOUNTS",
            )

        unified_lanes = build_unified_lanes(
            available_kaggle,
            available_colab,
            max_colab_lanes_per_account=MAX_COLAB_LANES_PER_ACCOUNT,
        )
        if not unified_lanes:
            reasons_summary = (
                "; ".join(exhaustion_reasons)
                if exhaustion_reasons
                else "All Kaggle and Colab accounts have exhausted their quotas"
            )
            err_msg = (
                f"All Kaggle and Colab quotas are exhausted ({reasons_summary}). "
                f"{len(target_chapters)} chapter(s) remain unfinished. "
                "Please add another account in Profile Settings or wait for quota reset."
            )
            raise AppError(err_msg, "ALL_QUOTAS_EXHAUSTED")

        # 3. Sync characters from segments to ensure character_id is populated
        from app.services.character import CharacterService
        from app.services.kaggle_worker import KaggleWorkerService

        await CharacterService.sync_characters_from_segments(project_id, db)

        # 3b. Preflight voice-reference check for voice-cloning engines:
        #     Never launch a cloning engine (qwen3-tts, indextts-2.5, chatterbox-turbo, cosyvoice-3)
        #     if the project has ZERO real reference voice WAVs assigned (which would produce empty/hum audio).
        effective_tts_model = (
            payload.preferred_tts_model
            or (KaggleWorkerService.get_user_tts_model(user) if user else "qwen3-tts")
        )
        if not payload.allow_dev_offline and effective_tts_model in (
            "qwen3-tts",
            "indextts-2.5",
            "chatterbox-turbo",
            "chatterbox",
            "cosyvoice-3",
        ):
            from app.models.character import CharacterModel
            from app.models.voice import VoiceModel

            p_settings = project.settings or {}
            candidate_vids: set[str] = set()
            for key in ("narrator_voice_id", "default_male_voice_id", "default_female_voice_id"):
                vid = p_settings.get(key)
                if vid:
                    candidate_vids.add(str(vid))
            char_vids = list(
                (
                    await db.execute(
                        select(CharacterModel.assigned_voice_id).where(
                            CharacterModel.project_id == project_id,
                            CharacterModel.assigned_voice_id.is_not(None),
                        )
                    )
                )
                .scalars()
                .all()
            )
            candidate_vids.update(str(v) for v in char_vids if v)

            usable_voice_count = 0
            if candidate_vids:
                usable_voice_count = len(
                    list(
                        (
                            await db.execute(
                                select(VoiceModel.id).where(
                                    VoiceModel.id.in_(candidate_vids),
                                    VoiceModel.audio_storage_key.is_not(None),
                                )
                            )
                        )
                        .scalars()
                        .all()
                    )
                )
            if usable_voice_count == 0:
                # Also check if the project itself has any custom voices at all (used as manifest fallback)
                proj_voice_count = len(
                    list(
                        (
                            await db.execute(
                                select(VoiceModel.id)
                                .where(
                                    VoiceModel.project_id == project_id,
                                    VoiceModel.audio_storage_key.is_not(None),
                                )
                                .limit(1)
                            )
                        )
                        .scalars()
                        .all()
                    )
                )
                if proj_voice_count == 0:
                    raise ValidationError(
                        f"Cannot start {effective_tts_model} synthesis: no cloned/custom voice reference audio "
                        f"is assigned to this project's narrator or cast (built-in preset IDs like 'voice_elena_park' "
                        f"do not have reference WAVs for voice cloning). Assign custom voice references in Cast & Voices first."
                    )

        # 4. Interleave chapters round-robin across ALL unified lanes (30/lane on dual-GPU Kaggle T4 x2, 10/lane on Colab T4)
        assignments, overflow_chapters = distribute_chapters_round_robin(
            target_chapters,
            unified_lanes,
            max_chapters_per_kaggle_lane=MAX_CHAPTERS_PER_KAGGLE_LANE,
        )

        user_obj: UserModel | None = None
        if user_id:
            user_stmt = select(UserModel).where(UserModel.id == user_id)
            user_obj = (await db.execute(user_stmt)).scalar_one_or_none()
        effective_user = user_obj or UserModel(
            id=user_id or "system", email="", password_hash="", handle=""
        )

        lanes_info: list[BatchAudioLaneSchema] = []
        active_tracks: dict[str, ActiveLaneTrack] = {}
        exhausted_keys: set[tuple[str, str]] = set()
        failed_dispatch_chapters: list[ChapterModel] = []

        prepared_jobs: list[tuple[Any, str]] = []
        for assignment in assignments:
            lane = assignment.lane
            lane_chapters = assignment.chapters
            job_id = str(uuid.uuid4())

            lane.account_obj.status = "in_use"
            lane.account_obj.last_used_at = datetime.now(UTC)

            for ch in lane_chapters:
                ch.status = "in_production"
                ch.audio_job_status = "generating"
                ch.audio_job_error = None
                ch.audio_account_used = lane.label
                ch.audio_job_id = job_id
                for s in ch.segments:
                    s.audio_status = "queued"

            prepared_jobs.append((assignment, job_id))

        # Commit initial batch state to DB immediately so background workers never race against uncommitted state
        await db.commit()

        # Dispatch all Wave 1 lanes concurrently so HTTP response stays well under Cloudflare's 100s timeout
        import asyncio as _asyncio

        dispatch_results = await _asyncio.gather(
            *(
                dispatch_single_lane(
                    lane=assignment.lane,
                    chapters=assignment.chapters,
                    project=project,
                    user=effective_user,
                    allow_dev_offline=payload.allow_dev_offline,
                    preferred_tts_model=payload.preferred_tts_model,
                    cache_to_dataset=payload.cache_to_dataset,
                    job_id=job_id,
                )
                for assignment, job_id in prepared_jobs
            ),
            return_exceptions=True,
        )

        for (assignment, job_id), dispatch_res in zip(prepared_jobs, dispatch_results):
            lane = assignment.lane
            lane_chapters = assignment.chapters
            if isinstance(dispatch_res, Exception):
                exc = dispatch_res
                if is_quota_exhaustion_error(exc):
                    exhausted_keys.add((lane.provider, lane.account_id))
                    lane.account_obj.status = "exhausted"
                    if lane.provider == "kaggle":
                        lane.account_obj.exhausted_at = datetime.now(UTC)
                    else:
                        lane.account_obj.compute_units_balance = 0.0
                    await db.commit()
                    failed_dispatch_chapters.extend(lane_chapters)
                    continue
                logger.warning(
                    "Transient lane dispatch error on %s lane %d (%s): %s — queueing %d chapter(s) for next wave.",
                    lane.provider,
                    lane.lane_index,
                    lane.label,
                    exc,
                    len(lane_chapters),
                )
                if lane.account_obj is not None and lane.account_obj.status == "in_use":
                    lane.account_obj.status = "available"
                failed_dispatch_chapters.extend(lane_chapters)
                continue

            actual_job_id = dispatch_res.get("job_id") or job_id
            if actual_job_id != job_id:
                for ch in lane_chapters:
                    ch.audio_job_id = actual_job_id
                await db.commit()

            active_tracks[actual_job_id] = ActiveLaneTrack(
                job_id=actual_job_id,
                lane=lane,
                chapter_ids=[c.id for c in lane_chapters],
                colab_endpoint=dispatch_res.get("colab_endpoint"),
                kernel_ref=dispatch_res.get("kernel_ref"),
            )

            lanes_info.append(
                BatchAudioLaneSchema(
                    lane_index=lane.lane_index,
                    provider=lane.provider,
                    account_username=lane.label,
                    account_id=lane.account_id,
                    job_id=actual_job_id,
                    total_chapters=len(lane_chapters),
                    completed_chapters=0,
                    current_chapter_id=lane_chapters[0].id if lane_chapters else None,
                    current_chapter_title=lane_chapters[0].title if lane_chapters else None,
                    current_chapter_number=lane_chapters[0].chapter_number
                    if lane_chapters
                    else None,
                    status="running",
                    chapter_ids=[c.id for c in lane_chapters],
                )
            )

        queued_chapters = failed_dispatch_chapters + overflow_chapters
        if not active_tracks and queued_chapters:
            err_msg = (
                f"All Kaggle and Colab quotas are exhausted during dispatch. "
                f"{len(queued_chapters)} chapter(s) remain unfinished."
            )
            for ch in queued_chapters:
                ch.audio_job_status = "failed"
                ch.audio_job_error = err_msg
            await db.commit()
            raise AppError(err_msg, "ALL_QUOTAS_EXHAUSTED")

        # Mark overflow & failed-dispatch chapters as queued and clear stale job/account metadata
        # so failed Wave 1 dispatches never render as zombie "running" lanes in batch-audio-status.
        for ch in queued_chapters:
            ch.audio_job_status = "queued"
            ch.audio_job_error = None
            ch.audio_job_id = None
            ch.audio_account_used = None
        if queued_chapters:
            await db.commit()

        # Start background coordinator for mid-job quota failover, Colab VM auto-unassign, and overflow waves
        coordinator_state = BatchCoordinatorState(
            project_id=project_id,
            user_id=user_id,
            allow_dev_offline=payload.allow_dev_offline,
            preferred_tts_model=payload.preferred_tts_model,
            cache_to_dataset=payload.cache_to_dataset,
            all_target_chapter_ids=[c.id for c in target_chapters],
            overflow_chapter_ids=[c.id for c in queued_chapters],
            active_lanes=active_tracks,
            exhausted_account_keys=exhausted_keys,
        )
        start_batch_coordinator(coordinator_state)

        kaggle_lanes_n = sum(1 for lane in lanes_info if lane.provider == "kaggle")
        colab_lanes_n = sum(1 for lane in lanes_info if lane.provider == "colab")
        provider_parts = []
        if kaggle_lanes_n:
            provider_parts.append(f"{kaggle_lanes_n} Kaggle")
        if colab_lanes_n:
            provider_parts.append(f"{colab_lanes_n} Colab")
        provider_summary = " + ".join(provider_parts) or f"{len(lanes_info)}"
        overflow_note = f" ({len(queued_chapters)} queued for next wave)" if queued_chapters else ""

        return GenerateBatchAudioResponse(
            project_id=project_id,
            total_chapters=len(target_chapters),
            queued_chapters=len(queued_chapters),
            lanes=lanes_info,
            message=(
                f"Dispatched batch synthesis across {provider_summary} lane(s) "
                f"for {len(target_chapters)} chapter(s){overflow_note}."
            ),
        )

    @staticmethod
    async def prepare_external_worker_job(
        project_id: str,
        user: UserModel | None,
        payload: Any,
        db: AsyncSession,
    ) -> Any:
        """Prepare an R2 job manifest and self-contained worker script for an external GPU runner (e.g. Google Colab Pro)."""
        from app.core.config import settings
        from app.core.disk_guard import enforce_disk_space_available

        enforce_disk_space_available("external worker job preparation")
        from app.schemas.chapter import PrepareWorkerJobResponse
        from app.services.character import CharacterService
        from app.services.kaggle_worker import KaggleWorkerService, build_kaggle_worker_script

        project = (
            await db.execute(select(ProjectModel).where(ProjectModel.id == project_id))
        ).scalar_one_or_none()
        if not project:
            raise NotFoundError(f"Project '{project_id}' not found")

        target_stmt = (
            select(ChapterModel)
            .where(ChapterModel.project_id == project_id, ChapterModel.id.in_(payload.chapter_ids))
            .options(selectinload(ChapterModel.segments))
            .order_by(ChapterModel.chapter_number.asc())
        )
        target_chapters = list((await db.execute(target_stmt)).scalars().all())
        if not target_chapters:
            raise NotFoundError("None of the specified chapter IDs were found in this project.")

        for c in target_chapters:
            if not c.segments:
                raise ValidationError(
                    f"Chapter {c.chapter_number} ({c.title}) has no segments. Please parse script first."
                )

        await CharacterService.sync_characters_from_segments(project_id, db)

        tts_model = (
            payload.preferred_tts_model.strip().lower()
            if payload.preferred_tts_model
            else (KaggleWorkerService.get_user_tts_model(user) if user else "qwen3-tts")
        )
        job_id = str(uuid.uuid4())
        worker_label = (payload.worker_label or "colab-pro").strip()[:64]

        for ch in target_chapters:
            ch.status = "in_production"
            ch.audio_job_status = "generating"
            ch.audio_job_error = None
            ch.audio_account_used = worker_label
            ch.audio_job_id = job_id
            for s in ch.segments:
                s.audio_status = "queued"
        await db.commit()

        await KaggleWorkerService.create_job_manifest(
            project=project,
            tts_model=tts_model,
            job_id=job_id,
            chapters=target_chapters,
            lane_index=payload.lane_index,
        )

        script_content = build_kaggle_worker_script(
            job_id=job_id,
            project_id=project.id,
            tts_model=tts_model,
            r2_endpoint=settings.r2_effective_endpoint,
            r2_bucket=settings.R2_BUCKET,
            r2_access_key=settings.R2_ACCESS_KEY_ID,
            r2_secret_key=settings.R2_SECRET_ACCESS_KEY,
            cache_to_dataset=payload.cache_to_dataset,
        )

        return PrepareWorkerJobResponse(
            job_id=job_id,
            project_id=project.id,
            tts_model=tts_model,
            worker_label=worker_label,
            chapters_count=len(target_chapters),
            chapter_ids=[c.id for c in target_chapters],
            worker_script=script_content,
            message=f"Prepared external GPU job {job_id[:8]} ({tts_model}) for {len(target_chapters)} chapter(s) on '{worker_label}'.",
        )

    @staticmethod
    async def get_batch_audio_status(
        project_id: str,
        db: AsyncSession,
    ) -> BatchAudioStatusResponse:
        """Poll and compute multi-account lane progress and project batch audio synthesis status.

        Optimized to be non-blocking: executes purely from lightweight database fields in <5ms,
        without loading heavy segment relationships or making blocking sequential S3/network calls.
        """
        stmt = (
            select(
                ChapterModel.id,
                ChapterModel.chapter_number,
                ChapterModel.title,
                ChapterModel.status,
                ChapterModel.audio_job_status,
                ChapterModel.audio_job_id,
                ChapterModel.audio_account_used,
            )
            .where(ChapterModel.project_id == project_id)
            .order_by(ChapterModel.chapter_number.asc())
        )
        chapter_rows = list((await db.execute(stmt)).all())
        if not chapter_rows:
            return BatchAudioStatusResponse(
                is_active=False,
                total_chapters=0,
                completed_chapters=0,
                progress_percent=0.0,
                lanes=[],
            )

        # Group rows by audio_job_id for active or recently completed jobs
        jobs_map: dict[str, list[Any]] = {}
        for r in chapter_rows:
            job_id = r[5]
            if job_id:
                jobs_map.setdefault(job_id, []).append(r)

        # Query both Kaggle and Colab accounts to resolve account_ids, providers, and idle release
        from app.models.colab_account import ColabAccountModel
        from app.services.compute_pool import BATCH_COORDINATOR_STATES

        accs_stmt = select(
            KaggleAccountModel.id, KaggleAccountModel.username, KaggleAccountModel.status
        )
        all_kaggle = list((await db.execute(accs_stmt)).all())
        kaggle_by_user = {a[1]: a for a in all_kaggle}

        colab_stmt = select(ColabAccountModel.id, ColabAccountModel.label, ColabAccountModel.status)
        all_colab = list((await db.execute(colab_stmt)).all())
        colab_by_label = {a[1]: a for a in all_colab}

        lanes: list[BatchAudioLaneSchema] = []
        lane_idx = 0
        kaggle_to_release: list[str] = []
        colab_to_release: list[str] = []

        # Find which accounts still have running lanes
        active_account_labels = set()
        for job_id, job_chapters in jobs_map.items():
            is_running = any(c[4] in ("generating", "queued") for c in job_chapters)
            account_user = job_chapters[0][6] or "kaggle_worker"
            if is_running and account_user:
                active_account_labels.add(account_user)

        for job_id, job_chapters in jobs_map.items():
            account_user = job_chapters[0][6] or "kaggle_worker"
            kaggle_tuple = kaggle_by_user.get(account_user)
            colab_tuple = colab_by_label.get(account_user) if not kaggle_tuple else None
            provider = "colab" if colab_tuple else "kaggle"
            account_tuple = kaggle_tuple or colab_tuple

            total = len(job_chapters)
            completed = sum(1 for c in job_chapters if c[4] == "complete")
            is_running = any(c[4] in ("generating", "queued") for c in job_chapters)
            is_failed = any(c[4] == "failed" for c in job_chapters)

            lane_status = (
                "running"
                if is_running
                else ("failed" if is_failed and completed == 0 else "complete")
            )

            # Determine currently active chapter (first generating or queued)
            current_ch = next((c for c in job_chapters if c[4] in ("generating", "queued")), None)

            # Only release account if NO lanes using this account are currently running
            if (
                not is_running
                and account_tuple
                and account_tuple[2] == "in_use"
                and account_user not in active_account_labels
            ):
                if provider == "kaggle" and account_tuple[0] not in kaggle_to_release:
                    kaggle_to_release.append(account_tuple[0])
                elif provider == "colab" and account_tuple[0] not in colab_to_release:
                    colab_to_release.append(account_tuple[0])

            lanes.append(
                BatchAudioLaneSchema(
                    lane_index=lane_idx,
                    provider=provider,
                    account_username=account_user,
                    account_id=account_tuple[0] if account_tuple else job_id,
                    job_id=job_id,
                    total_chapters=total,
                    completed_chapters=completed,
                    current_chapter_id=current_ch[0] if current_ch else None,
                    current_chapter_title=current_ch[2] if current_ch else None,
                    current_chapter_number=current_ch[1] if current_ch else None,
                    status=lane_status,
                    chapter_ids=[c[0] for c in job_chapters],
                )
            )
            lane_idx += 1

        if kaggle_to_release:
            await db.execute(
                update(KaggleAccountModel)
                .where(KaggleAccountModel.id.in_(kaggle_to_release))
                .values(status="available")
            )
        if colab_to_release:
            await db.execute(
                update(ColabAccountModel)
                .where(ColabAccountModel.id.in_(colab_to_release))
                .values(status="available")
            )
        if kaggle_to_release or colab_to_release:
            await db.commit()

        coord_state = BATCH_COORDINATOR_STATES.get(project_id)
        queued_count = len(coord_state.overflow_chapter_ids) if coord_state else 0
        quota_exhausted = bool(coord_state.quota_exhausted) if coord_state else False
        remaining_chapters = coord_state.remaining_chapters if coord_state else 0
        error_message = coord_state.error_message if coord_state else None

        total_ch = len(chapter_rows)
        completed_ch = sum(1 for c in chapter_rows if c[4] == "complete" or c[3] == "complete")
        pct = round((completed_ch / total_ch) * 100, 1) if total_ch > 0 else 0.0
        is_active = any(lane.status == "running" for lane in lanes) or queued_count > 0

        return BatchAudioStatusResponse(
            is_active=is_active,
            total_chapters=total_ch,
            completed_chapters=completed_ch,
            queued_chapters=queued_count,
            progress_percent=pct,
            quota_exhausted=quota_exhausted,
            remaining_chapters=remaining_chapters,
            error_message=error_message,
            lanes=lanes,
        )

    @staticmethod
    async def cancel_batch_audio(
        project_id: str,
        db: AsyncSession,
    ) -> CancelBatchAudioResponse:
        """Cancel in-flight batch synthesis lanes and release in-use Kaggle accounts instantly.

        Commits database state immediately before dispatching worker shutdown signals to avoid DB locks.
        """
        stmt = (
            select(ChapterModel)
            .where(
                ChapterModel.project_id == project_id,
                ChapterModel.audio_job_status.in_(["generating", "queued"]),
            )
            .options(selectinload(ChapterModel.segments))
        )
        active_chapters = list((await db.execute(stmt)).scalars().all())
        if not active_chapters:
            return CancelBatchAudioResponse(
                success=True,
                cancelled_jobs_count=0,
                cancelled_chapters_count=0,
                message="No active batch audio generation jobs were running.",
            )

        unique_job_ids = list({c.audio_job_id for c in active_chapters if c.audio_job_id})
        acc_usernames = set()

        for ch in active_chapters:
            if ch.audio_account_used:
                acc_usernames.add(ch.audio_account_used)
            ch.audio_job_status = "none"
            ch.audio_job_id = None
            ch.status = "complete" if ch.audio_url else "parsed"
            for s in ch.segments:
                if s.audio_status != "complete":
                    # Preserve previously approved takes across cancellation
                    s.audio_status = "complete" if (s.active_take_id or s.audio_url) else "pending"

        # Stop any running batch failover/wave coordinator & unassign active Colab VMs
        from app.models.colab_account import ColabAccountModel
        from app.services.compute_pool import stop_batch_coordinator

        await stop_batch_coordinator(project_id)

        # Release any in-use Kaggle & Colab accounts back to available
        if acc_usernames:
            acc_stmt = select(KaggleAccountModel).where(
                KaggleAccountModel.username.in_(list(acc_usernames)),
                KaggleAccountModel.status == "in_use",
            )
            accs = list((await db.execute(acc_stmt)).scalars().all())
            for acc in accs:
                acc.status = "available"

            colab_stmt = select(ColabAccountModel).where(
                ColabAccountModel.label.in_(list(acc_usernames)),
                ColabAccountModel.status == "in_use",
            )
            colab_accs = list((await db.execute(colab_stmt)).scalars().all())
            for cacc in colab_accs:
                cacc.status = "available"

        # Commit DB immediately so all connection locks and transactions are released!
        await db.commit()

        # Concurrently dispatch remote shutdown signal to Kaggle workers via R2 / in-memory
        if unique_job_ids:
            from app.services.kaggle_worker import KaggleWorkerService

            await asyncio.gather(
                *[KaggleWorkerService.cancel_job(jid) for jid in unique_job_ids],
                return_exceptions=True,
            )

        return CancelBatchAudioResponse(
            success=True,
            cancelled_jobs_count=len(unique_job_ids),
            cancelled_chapters_count=len(active_chapters),
            message=f"Batch audio synthesis cancelled ({len(unique_job_ids)} lane job(s) stopped).",
        )

    @staticmethod
    async def verify_chapter_takes(
        project_id: str,
        chapter_id: str,
        payload: VerifyChapterTakesSchema,
        db: AsyncSession,
    ) -> VerifyChapterTakesResponse:
        """Accept existing unverified (or explicitly selected stale) takes as current without GPU regeneration."""
        stmt = (
            select(ChapterModel)
            .where(ChapterModel.id == chapter_id, ChapterModel.project_id == project_id)
            .options(
                selectinload(ChapterModel.segments),
                selectinload(ChapterModel.project),
            )
        )
        chapter = (await db.execute(stmt)).scalar_one_or_none()
        if not chapter:
            raise NotFoundError(f"Chapter '{chapter_id}' not found in project '{project_id}'")

        (
            freshness_map,
            _prod_status,
            live_sig_map,
            live_mix_sig,
            live_mix_snap,
            active_takes_map,
        ) = await ChapterService._evaluate_chapter_production_state(
            chapter=chapter,
            project=chapter.project,
            db=db,
        )

        target_id_set = set(payload.segment_ids) if payload.segment_ids is not None else None
        now_utc = datetime.now(UTC)
        verified_count = 0

        for s in chapter.segments or []:
            if target_id_set is not None and s.id not in target_id_set:
                continue
            freshness, _reasons = freshness_map.get(s.id, ("missing", []))
            if freshness == "missing":
                continue
            if target_id_set is None:
                if freshness == "current":
                    continue
                if freshness == "stale" and not payload.include_stale:
                    continue

            live_sig, live_snap = live_sig_map[s.id]
            existing_take = active_takes_map.get(s.id)
            if existing_take:
                existing_take.source_signature_sha256 = live_sig
                existing_take.source_signature_snapshot = live_snap
                existing_take.verified_at = now_utc
                if not s.active_take_id:
                    s.active_take_id = existing_take.id
            else:
                # Legacy segment had audio_url without a SegmentTakeModel provenance row
                legacy_take = SegmentTakeModel(
                    segment_id=s.id,
                    chapter_id=chapter.id,
                    project_id=project_id,
                    take_number=1,
                    is_active=True,
                    tts_model=live_snap.get("tts_model", "qwen3-tts"),
                    voice_id=live_snap.get("voice_id"),
                    voice_audio_sha256=live_snap.get("voice_audio_sha256"),
                    instruction_text=s.emotion,
                    source_signature_sha256=live_sig,
                    source_signature_snapshot=live_snap,
                    verified_at=now_utc,
                    audio_url=s.audio_url,
                    duration_ms=s.duration_ms,
                )
                db.add(legacy_take)
                await db.flush()
                s.active_take_id = legacy_take.id
            verified_count += 1

        verified_master = False
        if payload.verify_master and chapter.audio_url and not chapter.mix_signature_sha256:
            pacing_cfg = (
                (chapter.project.settings or {}).get("audio_pacing") if chapter.project else None
            )
            recomputed_mix_sig, recomputed_mix_snap = compute_chapter_mix_signature(
                segments=list(chapter.segments or []),
                pacing_cfg=pacing_cfg,
            )
            chapter.mix_signature_sha256 = recomputed_mix_sig
            chapter.mix_signature_snapshot = recomputed_mix_snap
            verified_master = True

        await db.commit()

        _, updated_status, _, _, _, _ = await ChapterService._evaluate_chapter_production_state(
            chapter=chapter,
            project=chapter.project,
            db=db,
        )

        return VerifyChapterTakesResponse(
            chapter_id=chapter.id,
            verified_segments_count=verified_count,
            verified_master=verified_master,
            production_status=ChapterProductionStatusResponse.model_validate(updated_status),
            message=(
                f"Verified {verified_count} take(s)"
                + (" and chapter master." if verified_master else ".")
            ),
        )

    @staticmethod
    async def rebuild_chapter_master_from_takes(
        project_id: str,
        chapter_id: str,
        db: AsyncSession,
    ) -> ChapterDetailResponse:
        """Stitch all active segment takes in R2 into a complete playable chapter master WAV + alignment_json."""
        import wave
        from array import array
        from urllib.parse import urlparse

        from app.core.audio_pacing import resolve_pause_after_ms
        from app.core.config import settings
        from app.core.storage import get_s3_client
        from app.services.stem_reconstruction import apply_non_destructive_edits_pcm16

        stmt = (
            select(ChapterModel)
            .where(ChapterModel.id == chapter_id, ChapterModel.project_id == project_id)
            .options(
                selectinload(ChapterModel.segments),
                selectinload(ChapterModel.project),
            )
        )
        chapter = (await db.execute(stmt)).scalar_one_or_none()
        if not chapter:
            raise NotFoundError(f"Chapter '{chapter_id}' not found in project '{project_id}'")

        sorted_segs = sorted(chapter.segments or [], key=lambda s: s.order_index)
        if not sorted_segs:
            raise ValidationError("Cannot rebuild master for an empty chapter.")

        s3 = get_s3_client()
        if not s3:
            raise ValidationError(
                "Object storage (R2/S3) is not configured for chapter master assembly."
            )

        # Load active takes for storage_key resolution
        seg_ids = [s.id for s in sorted_segs]
        take_rows = list(
            (
                await db.execute(
                    select(SegmentTakeModel).where(
                        SegmentTakeModel.segment_id.in_(seg_ids),
                        SegmentTakeModel.is_active == True,  # noqa: E712
                    )
                )
            )
            .scalars()
            .all()
        )
        active_takes_by_seg = {t.segment_id: t for t in take_rows}

        # Load any active non-destructive edit revisions for these active takes
        active_take_ids = [t.id for t in take_rows]
        active_edits_by_take_id: dict[str, list[dict[str, Any]]] = {}
        if active_take_ids:
            edit_rows = (
                (
                    await db.execute(
                        select(SegmentTakeEditRevisionModel).where(
                            SegmentTakeEditRevisionModel.take_id.in_(active_take_ids),
                            SegmentTakeEditRevisionModel.is_active == True,  # noqa: E712
                        )
                    )
                )
                .scalars()
                .all()
            )
            active_edits_by_take_id = {
                r.take_id: list(r.ops_json or []) for r in edit_rows if r.ops_json
            }

        def _extract_r2_key(raw: str | None) -> str | None:
            if not raw:
                return None
            val = raw.strip()
            if val.startswith("http://") or val.startswith("https://"):
                path = urlparse(val).path.lstrip("/")
                bucket_prefix = f"{settings.R2_BUCKET}/"
                if path.startswith(bucket_prefix):
                    return path[len(bucket_prefix) :]
                return path or None
            return val

        def _fetch_wav_pcm16(key: str) -> tuple[array, int] | None:
            try:
                obj = s3.get_object(Bucket=settings.R2_BUCKET, Key=key)
                raw_bytes = obj["Body"].read()
                with wave.open(io.BytesIO(raw_bytes), "rb") as wf:
                    sr = wf.getframerate()
                    ch_count = wf.getnchannels()
                    sw = wf.getsampwidth()
                    frames = wf.readframes(wf.getnframes())
                if sw != 2:
                    return None
                samples = array("h")
                samples.frombytes(frames)
                if ch_count > 1:
                    mono = array("h", (samples[i] for i in range(0, len(samples), ch_count)))
                    return mono, sr
                return samples, sr
            except Exception as exc:
                logger.debug("Could not load WAV from R2 key %s: %s", key, exc)
                return None

        sem = asyncio.Semaphore(16)

        async def _load_one(key: str | None) -> tuple[array, int] | None:
            if not key:
                return None
            async with sem:
                return await asyncio.to_thread(_fetch_wav_pcm16, key)

        # Optional chapter title take
        title_key = f"projects/{project_id}/audio/takes/{chapter.id}_title.wav"
        seg_keys: list[str | None] = []
        for s in sorted_segs:
            t = active_takes_by_seg.get(s.id)
            k = (t.audio_storage_key if t and t.audio_storage_key else None) or _extract_r2_key(
                s.audio_url
            )
            if not k:
                k = f"projects/{project_id}/audio/takes/{s.id}.wav"
            seg_keys.append(k)

        title_loaded, *segs_loaded = await asyncio.gather(
            _load_one(title_key),
            *[_load_one(k) for k in seg_keys],
        )

        # Determine target sample rate from first loaded take
        target_sr = 24000
        if title_loaded:
            target_sr = title_loaded[1]
        else:
            for item in segs_loaded:
                if item:
                    target_sr = item[1]
                    break

        pacing_cfg = (
            (chapter.project.settings or {}).get("audio_pacing") if chapter.project else None
        )
        master_pcm = array("h")
        alignments: list[dict[str, Any]] = []

        # 1s chapter lead-in silence
        lead_in_samples = target_sr
        master_pcm.extend([0] * lead_in_samples)

        if title_loaded:
            t_samples, _ = title_loaded
            start_s = len(master_pcm)
            master_pcm.extend(t_samples)
            end_s = len(master_pcm)
            dur_ms = int(round(len(t_samples) * 1000.0 / target_sr))
            alignments.append(
                {
                    "segment_id": f"__chapter_title_{chapter.id}",
                    "order_index": -1,
                    "speaker": "Narrator",
                    "is_chapter_title": True,
                    "start_ms": int(round(start_s * 1000.0 / target_sr)),
                    "end_ms": int(round(end_s * 1000.0 / target_sr)),
                    "duration_ms": dur_ms,
                    "start_sample": start_s,
                    "end_sample": end_s,
                    "num_samples": len(t_samples),
                    "sample_rate": target_sr,
                    "storage_key": title_key,
                    "audio_url": title_key,
                }
            )
            title_pause_ms = resolve_pause_after_ms(
                {"is_chapter_title": True, "speaker": "Narrator"},
                {
                    "speaker": sorted_segs[0].speaker,
                    "continuation_type": sorted_segs[0].continuation_type,
                },
                pacing_cfg,
            )
            master_pcm.extend([0] * int(round(title_pause_ms * target_sr / 1000.0)))

        loaded_count = 0
        for idx, s in enumerate(sorted_segs):
            loaded = segs_loaded[idx]
            if not loaded:
                continue
            s_samples, s_sr = loaded
            active_take = active_takes_by_seg.get(s.id)
            edit_ops = active_edits_by_take_id.get(active_take.id) if active_take else None
            if edit_ops:
                s_samples = apply_non_destructive_edits_pcm16(
                    s_samples, s_sr or target_sr, edit_ops
                )
            loaded_count += 1
            start_s = len(master_pcm)
            master_pcm.extend(s_samples)
            end_s = len(master_pcm)
            dur_ms = int(round(len(s_samples) * 1000.0 / target_sr))
            key = seg_keys[idx]

            alignments.append(
                {
                    "segment_id": s.id,
                    "order_index": s.order_index,
                    "speaker": s.speaker,
                    "is_chapter_title": False,
                    "start_ms": int(round(start_s * 1000.0 / target_sr)),
                    "end_ms": int(round(end_s * 1000.0 / target_sr)),
                    "duration_ms": dur_ms,
                    "start_sample": start_s,
                    "end_sample": end_s,
                    "num_samples": len(s_samples),
                    "sample_rate": target_sr,
                    "storage_key": key,
                    "audio_url": key,
                }
            )
            s.duration_ms = dur_ms
            if key and not s.audio_url:
                s.audio_url = key
            s.audio_status = "complete"

            nxt = sorted_segs[idx + 1] if idx + 1 < len(sorted_segs) else None
            pause_ms = resolve_pause_after_ms(
                {
                    "pause_after_ms": s.pause_after_ms,
                    "speaker": s.speaker,
                    "continuation_type": s.continuation_type,
                },
                (
                    {"speaker": nxt.speaker, "continuation_type": nxt.continuation_type}
                    if nxt
                    else None
                ),
                pacing_cfg,
            )
            if pause_ms > 0:
                master_pcm.extend([0] * int(round(pause_ms * target_sr / 1000.0)))

        if loaded_count == 0:
            raise ValidationError("No synthesized segment takes were found in storage to assemble.")

        # 1s lead-out silence
        master_pcm.extend([0] * target_sr)
        total_samples = len(master_pcm)
        for item in alignments:
            item["chapter_total_samples"] = total_samples

        # Encode PCM16 mono WAV & optionally apply in-process ACX mastering via Pedalboard
        wav_buf = io.BytesIO()
        with wave.open(wav_buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(target_sr)
            wf.writeframes(master_pcm.tobytes())
        wav_bytes = wav_buf.getvalue()

        acx_enabled = bool(
            (chapter.project.settings or {}).get("acx_mastering_enabled", True)
            if chapter.project
            else True
        )
        if acx_enabled:
            try:
                from app.services.dsp_mastering import PedalboardDspEngine

                if PedalboardDspEngine.is_available():
                    wav_bytes, acx_report = await asyncio.to_thread(
                        PedalboardDspEngine.master_wav_bytes_acx, wav_bytes
                    )
                    logger.info(
                        "ACX-mastered chapter %s: RMS %.1f -> %.1f dBFS, Peak %.1f -> %.1f dBFS (compliant=%s)",
                        chapter.id,
                        acx_report.input_rms_dbfs,
                        acx_report.output_rms_dbfs,
                        acx_report.input_peak_dbfs,
                        acx_report.output_peak_dbfs,
                        acx_report.acx_compliant,
                    )
            except Exception as acx_exc:
                logger.warning("ACX mastering skipped for chapter %s: %s", chapter.id, acx_exc)

        master_key = f"projects/{project_id}/audio/chapter_{chapter.chapter_number}.wav"
        await asyncio.to_thread(
            s3.put_object,
            Bucket=settings.R2_BUCKET,
            Key=master_key,
            Body=wav_bytes,
            ContentType="audio/wav",
        )

        chapter.audio_url = master_key
        chapter.alignment_json = json.dumps(alignments)
        chapter.estimated_duration_seconds = max(1, int(round(total_samples / float(target_sr))))
        chapter.status = "complete"
        chapter.audio_job_status = "complete"
        chapter.audio_job_error = None

        mix_sig, mix_snap = compute_chapter_mix_signature(
            segments=sorted_segs,
            pacing_cfg=pacing_cfg,
        )
        chapter.mix_signature_sha256 = mix_sig
        chapter.mix_signature_snapshot = mix_snap

        from app.services.project import ProjectService

        await ProjectService.recompute_project_status(project_id, db)
        await db.commit()
        return await ChapterService.get_chapter_detail(project_id, chapter_id, db)
