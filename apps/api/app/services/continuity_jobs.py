"""Background Job Runner for Cross-Chapter Continuity Audits.

Runs deterministic, hybrid, or deep continuity scans asynchronously off the HTTP
request lifecycle with live progress updates, cancellation support, and
fingerprint-based issue upsert (preserving dismissed intentional plot points).
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any

from app.db.session import get_session_factory
from app.models.continuity import ContinuityAuditRunModel, ContinuityIssueModel
from app.schemas.continuity import ContinuityAuditStartSchema
from app.services.continuity_engine import ContinuityEngineService, DetectedIssueCandidate
from novelova_core.exceptions import NotFoundError
from novelova_core.logging import setup_logger
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

logger = setup_logger("novelova.continuity_jobs")

_ACTIVE_CONTINUITY_TASKS: dict[str, asyncio.Task[Any]] = {}
_CANCEL_FLAGS: set[str] = set()


class ContinuityJobService:
    @classmethod
    async def start_audit_run(
        cls,
        *,
        project_id: str,
        user_id: str | None,
        payload: ContinuityAuditStartSchema,
        db: AsyncSession,
    ) -> ContinuityAuditRunModel:
        run = ContinuityAuditRunModel(
            project_id=project_id,
            user_id=user_id,
            mode=payload.mode,
            status="pending",
            chapter_start=payload.chapter_start,
            chapter_end=payload.chapter_end,
            progress_percent=0,
            stage="queued",
            stage_label="Queued continuity audit...",
        )
        db.add(run)
        await db.commit()
        await db.refresh(run)

        task = asyncio.create_task(
            cls._execute_run(
                run_id=run.id,
                project_id=project_id,
                payload=payload,
            )
        )
        _ACTIVE_CONTINUITY_TASKS[run.id] = task
        task.add_done_callback(lambda _t, rid=run.id: _ACTIVE_CONTINUITY_TASKS.pop(rid, None))
        return run

    @classmethod
    async def execute_run_inline(
        cls,
        *,
        project_id: str,
        user_id: str | None,
        payload: ContinuityAuditStartSchema,
        db: AsyncSession,
    ) -> ContinuityAuditRunModel:
        """Synchronous-await helper useful for deterministic unit/integration tests."""
        run = ContinuityAuditRunModel(
            project_id=project_id,
            user_id=user_id,
            mode=payload.mode,
            status="running",
            chapter_start=payload.chapter_start,
            chapter_end=payload.chapter_end,
            progress_percent=5,
            stage="running",
            stage_label="Starting continuity audit...",
            started_at=datetime.now(UTC),
        )
        db.add(run)
        await db.commit()
        await db.refresh(run)
        await cls._run_pipeline(run=run, project_id=project_id, payload=payload, db=db)
        await db.refresh(run)
        return run

    @classmethod
    async def cancel_run(
        cls,
        *,
        project_id: str,
        run_id: str,
        db: AsyncSession,
    ) -> ContinuityAuditRunModel:
        run = await db.get(ContinuityAuditRunModel, run_id)
        if not run or run.project_id != project_id:
            raise NotFoundError(f"Continuity audit run '{run_id}' not found")

        _CANCEL_FLAGS.add(run_id)
        if run.status in ("pending", "running"):
            run.status = "cancelled"
            run.stage = "cancelled"
            run.stage_label = "Cancelled by user"
            run.completed_at = datetime.now(UTC)
            await db.commit()
            await db.refresh(run)
        return run

    @classmethod
    async def _execute_run(
        cls,
        *,
        run_id: str,
        project_id: str,
        payload: ContinuityAuditStartSchema,
    ) -> None:
        session_factory = get_session_factory()
        async with session_factory() as db:
            run = await db.get(ContinuityAuditRunModel, run_id)
            if not run:
                return
            run.status = "running"
            run.started_at = datetime.now(UTC)
            run.progress_percent = 5
            run.stage = "running"
            run.stage_label = "Starting continuity audit..."
            await db.commit()

            try:
                await cls._run_pipeline(run=run, project_id=project_id, payload=payload, db=db)
            except Exception as exc:
                logger.exception("Continuity audit run %s failed: %s", run_id, exc)
                run.status = "failed"
                run.stage = "failed"
                run.stage_label = "Audit failed"
                run.error_message = str(exc)[:1000]
                run.completed_at = datetime.now(UTC)
                await db.commit()
            finally:
                _CANCEL_FLAGS.discard(run_id)

    @classmethod
    async def _run_pipeline(
        cls,
        *,
        run: ContinuityAuditRunModel,
        project_id: str,
        payload: ContinuityAuditStartSchema,
        db: AsyncSession,
    ) -> None:
        run_id = run.id

        def is_cancelled() -> bool:
            return run_id in _CANCEL_FLAGS

        def update_progress_sync(pct: int, stage: str, label: str) -> None:
            run.progress_percent = min(99, max(0, pct))
            run.stage = stage
            run.stage_label = label

        combined_usage: dict[str, Any] = {
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
            "cached_tokens": 0,
            "estimated_cost_usd": 0.0,
            "adjudicated_count": 0,
            "chapters_extracted": 0,
        }

        # Tier 3: In deep mode, extract per-chapter continuity facts BEFORE deterministic cross-checks
        if payload.mode == "deep":
            deep_usage = await ContinuityEngineService.extract_project_facts(
                project_id=project_id,
                db=db,
                chapter_start=payload.chapter_start,
                chapter_end=payload.chapter_end,
                force_refresh=payload.force_refresh_facts,
                cancel_check=is_cancelled,
                progress_cb=update_progress_sync,
            )
            for k in (
                "prompt_tokens",
                "completion_tokens",
                "total_tokens",
                "cached_tokens",
                "chapters_extracted",
            ):
                combined_usage[k] += int(deep_usage.get(k) or 0)
            combined_usage["estimated_cost_usd"] = round(
                combined_usage["estimated_cost_usd"]
                + float(deep_usage.get("estimated_cost_usd") or 0.0),
                6,
            )

        if is_cancelled():
            run.status = "cancelled"
            run.stage = "cancelled"
            run.stage_label = "Cancelled"
            run.completed_at = datetime.now(UTC)
            await db.commit()
            return

        # Tier 1: Deterministic & graph checks ($0)
        candidates, stats = await ContinuityEngineService.run_deterministic_scan(
            project_id=project_id,
            db=db,
            chapter_start=payload.chapter_start,
            chapter_end=payload.chapter_end,
            categories=payload.categories,
            progress_cb=update_progress_sync,
        )

        # Tier 2: Targeted LLM adjudication (hybrid or deep mode)
        if payload.mode in ("hybrid", "deep") and candidates and not is_cancelled():
            adj_usage = await ContinuityEngineService.adjudicate_issues(
                candidates=candidates,
                max_items=payload.max_llm_adjudications,
                cancel_check=is_cancelled,
                progress_cb=update_progress_sync,
            )
            for k in (
                "prompt_tokens",
                "completion_tokens",
                "total_tokens",
                "cached_tokens",
                "adjudicated_count",
            ):
                combined_usage[k] += int(adj_usage.get(k) or 0)
            combined_usage["estimated_cost_usd"] = round(
                combined_usage["estimated_cost_usd"]
                + float(adj_usage.get("estimated_cost_usd") or 0.0),
                6,
            )

        if is_cancelled():
            run.status = "cancelled"
            run.stage = "cancelled"
            run.stage_label = "Cancelled"
            run.completed_at = datetime.now(UTC)
            await db.commit()
            return

        # Persist / upsert issues while preserving dismissed fingerprints
        run.progress_percent = 95
        run.stage = "persisting"
        run.stage_label = "Saving continuity report..."
        open_counts = await cls._upsert_issues(
            project_id=project_id,
            run_id=run.id,
            candidates=candidates,
            full_project_scan=(
                payload.chapter_start is None
                and payload.chapter_end is None
                and not payload.categories
            ),
            db=db,
        )

        run.status = "completed"
        run.progress_percent = 100
        run.stage = "completed"
        run.stage_label = f"Completed — {open_counts['open']} open issue(s)"
        run.chapters_scanned = stats.get("chapters_scanned", 0)
        run.segments_scanned = stats.get("segments_scanned", 0)
        run.issues_found = open_counts["open"]
        run.errors_count = open_counts["error"]
        run.warnings_count = open_counts["warning"]
        run.info_count = open_counts["info"]
        run.llm_usage_json = combined_usage
        run.completed_at = datetime.now(UTC)
        await db.commit()

    @classmethod
    async def _upsert_issues(
        cls,
        *,
        project_id: str,
        run_id: str,
        candidates: list[DetectedIssueCandidate],
        full_project_scan: bool,
        db: AsyncSession,
    ) -> dict[str, int]:
        ex_stmt = select(ContinuityIssueModel).where(ContinuityIssueModel.project_id == project_id)
        existing_rows = list((await db.execute(ex_stmt)).scalars().all())
        existing_by_fp = {row.fingerprint: row for row in existing_rows}

        seen_fps: set[str] = set()
        for cand in candidates:
            seen_fps.add(cand.fingerprint)
            row = existing_by_fp.get(cand.fingerprint)
            if row is not None:
                # Preserve dismissed status & note across re-scans!
                row.run_id = run_id
                row.title = cand.title
                row.description = cand.description
                row.evidence_json = cand.evidence_json
                row.suggested_action_json = cand.suggested_action_json
                row.severity = cand.severity
                if cand.llm_verdict != "unreviewed":
                    row.llm_verdict = cand.llm_verdict
                    row.llm_confidence = cand.llm_confidence
                    row.llm_rationale = cand.llm_rationale
                if row.status == "resolved":
                    # Re-appeared after previously being marked resolved
                    row.status = "open"
                    row.resolved_at = None
            else:
                db.add(
                    ContinuityIssueModel(
                        project_id=project_id,
                        run_id=run_id,
                        fingerprint=cand.fingerprint,
                        category=cand.category,
                        severity=cand.severity,
                        rule_code=cand.rule_code,
                        title=cand.title,
                        description=cand.description,
                        character_id=cand.character_id,
                        secondary_character_id=cand.secondary_character_id,
                        chapter_id=cand.chapter_id,
                        chapter_number=cand.chapter_number,
                        segment_id=cand.segment_id,
                        evidence_json=cand.evidence_json,
                        suggested_action_json=cand.suggested_action_json,
                        llm_verdict=cand.llm_verdict,
                        llm_confidence=cand.llm_confidence,
                        llm_rationale=cand.llm_rationale,
                        status="open",
                    )
                )

        # Auto-heal previously open issues that no longer reproduce on a full project scan
        if full_project_scan:
            now = datetime.now(UTC)
            for fp, row in existing_by_fp.items():
                if fp not in seen_fps and row.status == "open":
                    row.status = "resolved"
                    row.resolved_at = now
                    if not row.resolution_note:
                        row.resolution_note = "Auto-resolved on subsequent continuity audit."

        await db.flush()

        # Recompute open issue counts
        all_stmt = select(ContinuityIssueModel).where(
            ContinuityIssueModel.project_id == project_id,
            ContinuityIssueModel.status == "open",
        )
        open_rows = list((await db.execute(all_stmt)).scalars().all())
        return {
            "open": len(open_rows),
            "error": sum(1 for r in open_rows if r.severity == "error"),
            "warning": sum(1 for r in open_rows if r.severity == "warning"),
            "info": sum(1 for r in open_rows if r.severity == "info"),
        }
