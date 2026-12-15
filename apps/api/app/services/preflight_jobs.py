"""Background Job Manager for Manuscript Pre-Flight Studio (analyze & apply).

Runs long-running pre-flight scans and cleanups for large manuscripts (e.g. 37 MB+ EPUBs)
asynchronously off the HTTP request lifecycle with:
- Live progress percentage (0..100), stage labels, item counters, elapsed time, and ETA
- Atomic disk-persisted job state (`uploads/_preflight_jobs/{job_id}.json`) so polling
  works seamlessly across multi-worker Uvicorn deployments
- Clean cancellation support and automatic 2-hour TTL expiry
- Multipart R2 upload streaming when saving large cleaned `.txt` attachments
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from pathlib import Path
from typing import Any

from app.db.session import get_session_factory
from app.models.attachment import AttachmentModel
from app.schemas.attachment import AttachmentResponse
from app.schemas.preflight import (
    PreflightApplyResponse,
    PreflightCleanupPlan,
    PreflightJobStatusResponse,
    PreflightReportResponse,
)
from app.services.attachment import AttachmentService, sanitize_filename
from app.services.manuscript_preflight import (
    ManuscriptPreflightService,
    PreflightCancelledError,
)
from novelova_core.exceptions import ForbiddenError, NotFoundError
from novelova_core.logging import setup_logger

logger = setup_logger("novelova.preflight_jobs")

PREFLIGHT_JOB_TTL_SECONDS = 2 * 60 * 60  # 2 hours
_ACTIVE_TASKS: dict[str, asyncio.Task[Any]] = {}


def _jobs_dir() -> Path:
    d = AttachmentService.get_local_storage_dir().resolve() / "_preflight_jobs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _job_file(job_id: str) -> Path:
    try:
        norm = str(uuid.UUID(job_id))
    except ValueError as exc:
        raise NotFoundError(f"Pre-flight job '{job_id}' not found.") from exc
    root = _jobs_dir()
    target = (root / f"{norm}.json").resolve()
    if not target.is_relative_to(root):
        raise ForbiddenError("Invalid pre-flight job ID.")
    return target


def _write_state(job_id: str, state: dict[str, Any]) -> None:
    path = _job_file(job_id)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, default=str), encoding="utf-8")
    tmp.replace(path)


def _read_state(job_id: str) -> dict[str, Any]:
    path = _job_file(job_id)
    if not path.is_file():
        raise NotFoundError(f"Pre-flight job '{job_id}' not found or expired.")
    return json.loads(path.read_text(encoding="utf-8"))


def _sweep_old_jobs() -> None:
    try:
        now = time.time()
        for f in _jobs_dir().glob("*.json"):
            if now - f.stat().st_mtime > PREFLIGHT_JOB_TTL_SECONDS:
                f.unlink(missing_ok=True)
    except Exception:
        pass


def _state_to_response(state: dict[str, Any]) -> PreflightJobStatusResponse:
    started_at = float(state.get("started_at") or time.time())
    finished_at = state.get("finished_at")
    elapsed = max(0.0, float(finished_at or time.time()) - started_at)
    pct = int(state.get("progress_percent") or 0)
    status = state.get("status") or "queued"

    eta: float | None = None
    if status == "running" and 5 <= pct < 100 and elapsed >= 0.8:
        eta = round(max(1.0, elapsed * (100 - pct) / float(pct)), 1)

    report = (
        PreflightReportResponse.model_validate(state["report"]) if state.get("report") else None
    )
    apply_res = (
        PreflightApplyResponse.model_validate(state["apply_result"])
        if state.get("apply_result")
        else None
    )

    return PreflightJobStatusResponse(
        job_id=state["job_id"],
        kind=state["kind"],
        attachment_id=state["attachment_id"],
        status=status,
        progress_percent=pct,
        stage=str(state.get("stage") or status),
        stage_label=str(state.get("stage_label") or ""),
        processed_items=int(state.get("processed_items") or 0),
        total_items=int(state.get("total_items") or 0),
        elapsed_seconds=round(elapsed, 1),
        eta_seconds=eta,
        error=state.get("error"),
        report=report,
        apply_result=apply_res,
    )


class PreflightJobManager:
    @classmethod
    def get_job_status(cls, job_id: str, user_id: str) -> PreflightJobStatusResponse:
        state = _read_state(job_id)
        if state.get("user_id") != user_id:
            raise ForbiddenError("You do not have access to this pre-flight job.")
        return _state_to_response(state)

    @classmethod
    def cancel_job(cls, job_id: str, user_id: str) -> PreflightJobStatusResponse:
        state = _read_state(job_id)
        if state.get("user_id") != user_id:
            raise ForbiddenError("You do not have access to this pre-flight job.")
        if state.get("status") in ("queued", "running"):
            state["cancel_requested"] = True
            state["status"] = "cancelled"
            state["stage"] = "cancelled"
            state["stage_label"] = "Cancelled by user."
            state["finished_at"] = time.time()
            _write_state(job_id, state)
        return _state_to_response(state)

    @classmethod
    def _is_cancelled(cls, job_id: str) -> bool:
        try:
            st = _read_state(job_id)
            return bool(st.get("cancel_requested") or st.get("status") == "cancelled")
        except Exception:
            return False

    @classmethod
    def _update_progress(
        cls,
        job_id: str,
        pct: int,
        stage: str,
        stage_label: str,
        processed: int = 0,
        total: int = 0,
    ) -> None:
        try:
            st = _read_state(job_id)
            if st.get("cancel_requested") or st.get("status") == "cancelled":
                return
            st["status"] = "running"
            st["progress_percent"] = max(0, min(99, int(pct)))
            st["stage"] = stage
            st["stage_label"] = stage_label
            st["processed_items"] = int(processed)
            st["total_items"] = int(total)
            _write_state(job_id, st)
        except Exception:
            pass

    @classmethod
    async def start_analyze_job(
        cls,
        *,
        attachment_id: str,
        user_id: str,
        run_ai_diagnosis: bool = True,
    ) -> PreflightJobStatusResponse:
        _sweep_old_jobs()
        job_id = str(uuid.uuid4())
        state: dict[str, Any] = {
            "job_id": job_id,
            "kind": "analyze",
            "user_id": user_id,
            "attachment_id": attachment_id,
            "status": "queued",
            "progress_percent": 2,
            "stage": "queued",
            "stage_label": "Starting pre-flight scan…",
            "processed_items": 0,
            "total_items": 0,
            "started_at": time.time(),
            "finished_at": None,
            "cancel_requested": False,
            "error": None,
            "report": None,
            "apply_result": None,
        }
        _write_state(job_id, state)

        task = asyncio.create_task(
            cls._run_analyze_worker(
                job_id=job_id,
                attachment_id=attachment_id,
                run_ai_diagnosis=run_ai_diagnosis,
            )
        )
        _ACTIVE_TASKS[job_id] = task
        task.add_done_callback(lambda _t, jid=job_id: _ACTIVE_TASKS.pop(jid, None))
        return _state_to_response(state)

    @classmethod
    async def start_apply_job(
        cls,
        *,
        attachment_id: str,
        user_id: str,
        plan: PreflightCleanupPlan,
        output_filename: str | None = None,
    ) -> PreflightJobStatusResponse:
        _sweep_old_jobs()
        job_id = str(uuid.uuid4())
        state: dict[str, Any] = {
            "job_id": job_id,
            "kind": "apply",
            "user_id": user_id,
            "attachment_id": attachment_id,
            "status": "queued",
            "progress_percent": 2,
            "stage": "queued",
            "stage_label": "Starting manuscript cleanup…",
            "processed_items": 0,
            "total_items": 0,
            "started_at": time.time(),
            "finished_at": None,
            "cancel_requested": False,
            "error": None,
            "report": None,
            "apply_result": None,
        }
        _write_state(job_id, state)

        task = asyncio.create_task(
            cls._run_apply_worker(
                job_id=job_id,
                attachment_id=attachment_id,
                plan=plan,
                output_filename=output_filename,
            )
        )
        _ACTIVE_TASKS[job_id] = task
        task.add_done_callback(lambda _t, jid=job_id: _ACTIVE_TASKS.pop(jid, None))
        return _state_to_response(state)

    @classmethod
    async def _run_analyze_worker(
        cls,
        *,
        job_id: str,
        attachment_id: str,
        run_ai_diagnosis: bool,
    ) -> None:
        try:
            cls._update_progress(
                job_id, 5, "fetching_file", "Loading full uploaded manuscript from storage…"
            )
            factory = get_session_factory()
            async with factory() as db:
                attachment = await AttachmentService.get_attachment_by_id(attachment_id, db)
                if not attachment:
                    raise NotFoundError(f"Manuscript attachment '{attachment_id}' not found.")
                filename = attachment.filename
                size_mb = (attachment.size or 0) / (1024 * 1024)
                cls._update_progress(
                    job_id,
                    8,
                    "fetching_file",
                    f"Loading {filename} ({size_mb:.1f} MB)…",
                )
                raw_bytes = await AttachmentService.get_attachment_bytes(attachment)

            report = await ManuscriptPreflightService.analyze_bytes(
                data=raw_bytes,
                filename=filename,
                attachment_id=attachment_id,
                run_ai_diagnosis=run_ai_diagnosis,
                progress_cb=lambda pct, stg, lbl, done, tot: cls._update_progress(
                    job_id, pct, stg, lbl, done, tot
                ),
                cancel_check=lambda: cls._is_cancelled(job_id),
            )

            st = _read_state(job_id)
            if st.get("cancel_requested"):
                return
            st["status"] = "completed"
            st["progress_percent"] = 100
            st["stage"] = "completed"
            st["stage_label"] = (
                f"Pre-flight complete ({report.stats.estimated_final_chapters:,} clean chapters ready)"
            )
            st["finished_at"] = time.time()
            st["report"] = report.model_dump(mode="json")
            _write_state(job_id, st)
        except PreflightCancelledError:
            logger.info("Pre-flight analyze job %s cancelled.", job_id)
        except Exception as exc:
            logger.error("Pre-flight analyze job %s failed: %s", job_id, exc)
            try:
                st = _read_state(job_id)
                st["status"] = "failed"
                st["stage"] = "failed"
                st["stage_label"] = "Pre-flight scan failed."
                st["error"] = str(exc)
                st["finished_at"] = time.time()
                _write_state(job_id, st)
            except Exception:
                pass

    @classmethod
    async def _run_apply_worker(
        cls,
        *,
        job_id: str,
        attachment_id: str,
        plan: PreflightCleanupPlan,
        output_filename: str | None,
    ) -> None:
        try:
            cls._update_progress(job_id, 5, "fetching_file", "Loading full uploaded manuscript…")
            factory = get_session_factory()
            async with factory() as db:
                attachment = await AttachmentService.get_attachment_by_id(attachment_id, db)
                if not attachment:
                    raise NotFoundError(f"Manuscript attachment '{attachment_id}' not found.")
                filename = attachment.filename
                raw_bytes = await AttachmentService.get_attachment_bytes(attachment)

            cleaned_txt, metrics, warnings = await asyncio.to_thread(
                ManuscriptPreflightService.apply_plan_to_bytes,
                raw_bytes,
                filename,
                plan,
                progress_cb=lambda pct, stg, lbl, done, tot: cls._update_progress(
                    job_id, pct, stg, lbl, done, tot
                ),
                cancel_check=lambda: cls._is_cancelled(job_id),
            )

            if cls._is_cancelled(job_id):
                raise PreflightCancelledError("Pre-flight cleanup cancelled by user.")

            cls._update_progress(
                job_id,
                90,
                "uploading_cleaned",
                f"Saving TTS-ready manuscript ({metrics.chapters_written:,} chapters)…",
                metrics.chapters_written,
                metrics.chapters_written,
            )

            stem = Path(filename or "manuscript").stem
            out_name = (output_filename or f"{stem}_tts_ready.txt").strip()
            if not out_name.lower().endswith(".txt"):
                out_name += ".txt"

            cleaned_bytes = cleaned_txt.encode("utf-8")
            new_att_id = str(uuid.uuid4())
            safe_name = sanitize_filename(out_name)
            object_key = f"attachments/{new_att_id}/{safe_name}"
            local_path = AttachmentService.get_local_file_path(object_key)

            def _write_local() -> None:
                local_path.parent.mkdir(parents=True, exist_ok=True)
                local_path.write_bytes(cleaned_bytes)

            await asyncio.to_thread(_write_local)
            await AttachmentService._upload_local_file_to_r2(
                local_path=local_path,
                object_key=object_key,
                content_type="text/plain; charset=utf-8",
                size=len(cleaned_bytes),
            )

            async with factory() as db:
                cleaned_att = AttachmentModel(
                    id=new_att_id,
                    key=object_key,
                    filename=out_name,
                    content_type="text/plain; charset=utf-8",
                    size=len(cleaned_bytes),
                    claimed_at=None,
                )
                db.add(cleaned_att)
                await db.commit()
                await db.refresh(cleaned_att)
                presigned_url = AttachmentService.get_presigned_url(cleaned_att)

                apply_resp = PreflightApplyResponse(
                    original_attachment_id=attachment_id,
                    cleaned_attachment=AttachmentResponse(
                        id=cleaned_att.id,
                        filename=cleaned_att.filename,
                        content_type=cleaned_att.content_type,
                        size=cleaned_att.size,
                        claimed_at=cleaned_att.claimed_at,
                        url=presigned_url,
                        created_at=cleaned_att.created_at,
                    ),
                    metrics=metrics,
                    warnings=warnings,
                )

            st = _read_state(job_id)
            if st.get("cancel_requested"):
                return
            st["status"] = "completed"
            st["progress_percent"] = 100
            st["stage"] = "completed"
            st["stage_label"] = f"Cleaned {metrics.chapters_written:,} chapters ready for TTS."
            st["finished_at"] = time.time()
            st["apply_result"] = apply_resp.model_dump(mode="json")
            _write_state(job_id, st)
        except PreflightCancelledError:
            logger.info("Pre-flight apply job %s cancelled.", job_id)
        except Exception as exc:
            logger.error("Pre-flight apply job %s failed: %s", job_id, exc)
            try:
                st = _read_state(job_id)
                st["status"] = "failed"
                st["stage"] = "failed"
                st["stage_label"] = "Manuscript cleanup failed."
                st["error"] = str(exc)
                st["finished_at"] = time.time()
                _write_state(job_id, st)
            except Exception:
                pass
