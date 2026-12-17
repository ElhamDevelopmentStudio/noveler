"""Chapter Audio QA & Word-Level Forced Alignment Runner.

Wires WhisperX word-level timestamps into `ChapterModel.alignment_json` and persists
per-segment WER / spoken-tag leak / duration anomaly scores in `ChapterModel.packaging_metadata`.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from app.models.chapter import ChapterModel, ScriptSegmentModel
from app.services.audio_qa import align_and_score_segments
from novelova_core.exceptions import NotFoundError
from novelova_core.logging import setup_logger
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

logger = setup_logger("novelova.chapter_qa_runner")


class ChapterQaRunnerService:
    @staticmethod
    async def verify_chapter_from_asr(
        *,
        project_id: str,
        chapter_id: str,
        asr_words: list[dict[str, Any]],
        db: AsyncSession,
    ) -> dict[str, Any]:
        """Align ASR word timestamps to chapter segments, score WER/leaks, and persist results."""
        ch = (
            await db.execute(
                select(ChapterModel).where(
                    ChapterModel.id == chapter_id,
                    ChapterModel.project_id == project_id,
                )
            )
        ).scalar_one_or_none()
        if not ch:
            raise NotFoundError(f"Chapter '{chapter_id}' not found in project '{project_id}'")

        seg_rows = list(
            (
                await db.execute(
                    select(ScriptSegmentModel)
                    .where(ScriptSegmentModel.chapter_id == chapter_id)
                    .order_by(ScriptSegmentModel.order_index.asc())
                )
            )
            .scalars()
            .all()
        )

        # Pull existing segment time boundaries from alignment_json when available
        existing_bounds: dict[str, tuple[int, int]] = {}
        existing_align_list: list[dict[str, Any]] = []
        if ch.alignment_json:
            try:
                parsed = json.loads(ch.alignment_json)
                if isinstance(parsed, list):
                    existing_align_list = parsed
                elif isinstance(parsed, dict) and isinstance(parsed.get("segments"), list):
                    existing_align_list = parsed["segments"]
                for item in existing_align_list:
                    if not isinstance(item, dict):
                        continue
                    sid = str(item.get("segment_id") or item.get("id") or "")
                    if sid and "start_ms" in item and "end_ms" in item:
                        existing_bounds[sid] = (int(item["start_ms"]), int(item["end_ms"]))
            except (ValueError, TypeError):
                pass

        seg_inputs = []
        cursor_ms = 0
        for s in seg_rows:
            if s.id in existing_bounds:
                s_ms, e_ms = existing_bounds[s.id]
            elif s.duration_ms and s.duration_ms > 0:
                s_ms = cursor_ms
                e_ms = cursor_ms + int(s.duration_ms)
                cursor_ms = e_ms + max(0, int(s.pause_after_ms or 0))
            else:
                s_ms, e_ms = None, None

            seg_inputs.append(
                {
                    "id": s.id,
                    "order_index": s.order_index,
                    "text": s.text,
                    "start_ms": s_ms,
                    "end_ms": e_ms,
                }
            )

        qa_report = align_and_score_segments(seg_inputs, asr_words, spoken_tag_check=True)
        qa_report["verified_at"] = datetime.now(UTC).isoformat()

        # Enrich alignment_json with word-level timestamps per segment
        words_by_seg = {
            r["segment_id"]: r["words"] for r in qa_report["segments"] if r.get("words")
        }
        if existing_align_list:
            for item in existing_align_list:
                sid = str(item.get("segment_id") or item.get("id") or "")
                if sid in words_by_seg:
                    item["words"] = words_by_seg[sid]
            ch.alignment_json = json.dumps(existing_align_list, ensure_ascii=False)
        elif words_by_seg:
            synthesized_align = []
            for r in qa_report["segments"]:
                w_list = r["words"]
                synthesized_align.append(
                    {
                        "segment_id": r["segment_id"],
                        "order_index": r["order_index"],
                        "start_ms": w_list[0]["start_ms"] if w_list else 0,
                        "end_ms": w_list[-1]["end_ms"] if w_list else 0,
                        "words": w_list,
                    }
                )
            ch.alignment_json = json.dumps(synthesized_align, ensure_ascii=False)

        pkg_meta = dict(ch.packaging_metadata or {})
        pkg_meta["audio_qa"] = {
            "verified_at": qa_report["verified_at"],
            "overall_wer": qa_report["overall_wer"],
            "flagged_count": qa_report["flagged_count"],
            "flagged_segment_ids": qa_report["flagged_segment_ids"],
            "total_leaked_tags": qa_report["total_leaked_tags"],
            "passed": qa_report["passed"],
        }
        ch.packaging_metadata = pkg_meta
        await db.commit()

        logger.info(
            "Chapter QA verified for %s: WER=%.2f%%, flagged=%d/%d, leaked_tags=%d",
            chapter_id,
            qa_report["overall_wer"] * 100.0,
            qa_report["flagged_count"],
            qa_report["total_segments"],
            qa_report["total_leaked_tags"],
        )
        return qa_report
