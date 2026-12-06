"""API endpoints for Manuscript Pre-Flight Studio (analyze & non-destructive apply)."""

from __future__ import annotations

import asyncio
from pathlib import Path

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.user import UserModel
from app.schemas.attachment import AttachmentResponse
from app.schemas.preflight import (
    PreflightAnalyzeRequest,
    PreflightApplyRequest,
    PreflightApplyResponse,
    PreflightReportResponse,
)
from app.services.attachment import AttachmentService
from app.services.manuscript_preflight import ManuscriptPreflightService
from fastapi import APIRouter, Depends
from novelova_core.exceptions import NotFoundError
from novelova_core.models import ApiResponse
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter()


@router.post("/analyze", response_model=ApiResponse[PreflightReportResponse])
async def analyze_manuscript_preflight(
    payload: PreflightAnalyzeRequest,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ApiResponse[PreflightReportResponse]:
    """Scan an uploaded manuscript attachment and return a reviewable Pre-Flight Cleanup Plan."""
    attachment = await AttachmentService.get_attachment_by_id(payload.attachment_id, db)
    if not attachment:
        raise NotFoundError(f"Manuscript attachment '{payload.attachment_id}' not found.")

    raw_bytes = await AttachmentService.get_attachment_bytes(attachment)
    report = await ManuscriptPreflightService.analyze_bytes(
        data=raw_bytes,
        filename=attachment.filename,
        attachment_id=attachment.id,
        run_ai_diagnosis=payload.run_ai_diagnosis,
    )
    return ApiResponse(
        data=report,
        message="Manuscript pre-flight analysis completed",
    )


@router.post("/apply", response_model=ApiResponse[PreflightApplyResponse])
async def apply_manuscript_preflight(
    payload: PreflightApplyRequest,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ApiResponse[PreflightApplyResponse]:
    """Apply the approved Pre-Flight Cleanup Plan non-destructively, returning a new TTS-ready Attachment."""
    attachment = await AttachmentService.get_attachment_by_id(payload.attachment_id, db)
    if not attachment:
        raise NotFoundError(f"Manuscript attachment '{payload.attachment_id}' not found.")

    raw_bytes = await AttachmentService.get_attachment_bytes(attachment)
    cleaned_txt, metrics, warnings = await asyncio.to_thread(
        ManuscriptPreflightService.apply_plan_to_bytes,
        raw_bytes,
        attachment.filename,
        payload.plan,
    )

    stem = Path(attachment.filename or "manuscript").stem
    out_name = (payload.output_filename or f"{stem}_tts_ready.txt").strip()
    if not out_name.lower().endswith(".txt"):
        out_name += ".txt"

    cleaned_att, presigned_url = await AttachmentService.upload_bytes(
        content=cleaned_txt.encode("utf-8"),
        filename=out_name,
        content_type="text/plain; charset=utf-8",
        db=db,
    )
    await db.commit()

    return ApiResponse(
        data=PreflightApplyResponse(
            original_attachment_id=attachment.id,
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
        ),
        message="Cleaned TTS-ready manuscript created (original preserved for rollback)",
    )
