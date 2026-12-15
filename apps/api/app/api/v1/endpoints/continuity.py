"""REST API Endpoints for Cross-Chapter Continuity Checking."""

from __future__ import annotations

from collections import Counter

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.continuity import (
    ContinuityAuditRunModel,
    ContinuityFactModel,
    ContinuityIssueModel,
)
from app.models.user import UserModel
from app.schemas.continuity import (
    ContinuityAuditRunResponse,
    ContinuityAuditStartSchema,
    ContinuityDismissIssueSchema,
    ContinuityFactListResponse,
    ContinuityFactResponse,
    ContinuityIssueListResponse,
    ContinuityIssueResponse,
    ContinuityIssueSummaryCounts,
    ContinuityResolveIssueResponse,
    ContinuityResolveIssueSchema,
)
from app.services.continuity_jobs import ContinuityJobService
from app.services.continuity_resolver import ContinuityResolverService
from app.services.project import ProjectService
from fastapi import APIRouter, Depends, Query, status
from novelova_core.exceptions import NotFoundError
from novelova_core.models import ApiResponse
from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter()


@router.post(
    "/projects/{project_id}/continuity/audit",
    response_model=ApiResponse[ContinuityAuditRunResponse],
    status_code=status.HTTP_202_ACCEPTED,
    summary="Start a background cross-chapter continuity audit",
)
async def start_continuity_audit(
    project_id: str,
    payload: ContinuityAuditStartSchema = ContinuityAuditStartSchema(),
    db: AsyncSession = Depends(get_db),
    current_user: UserModel = Depends(get_current_user),
):
    await ProjectService.get_project_by_id(project_id, db)
    run = await ContinuityJobService.start_audit_run(
        project_id=project_id,
        user_id=current_user.id,
        payload=payload,
        db=db,
    )
    return ApiResponse(
        success=True,
        data=ContinuityAuditRunResponse.model_validate(run),
        message=f"Continuity audit ({payload.mode}) started",
    )


@router.get(
    "/projects/{project_id}/continuity/audit/latest",
    response_model=ApiResponse[ContinuityAuditRunResponse | None],
    summary="Get the latest continuity audit run for a project",
)
async def get_latest_continuity_audit(
    project_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: UserModel = Depends(get_current_user),
):
    stmt = (
        select(ContinuityAuditRunModel)
        .where(ContinuityAuditRunModel.project_id == project_id)
        .order_by(desc(ContinuityAuditRunModel.created_at))
        .limit(1)
    )
    run = (await db.execute(stmt)).scalars().first()
    return ApiResponse(
        success=True,
        data=ContinuityAuditRunResponse.model_validate(run) if run else None,
    )


@router.get(
    "/projects/{project_id}/continuity/audit/{run_id}",
    response_model=ApiResponse[ContinuityAuditRunResponse],
    summary="Poll a specific continuity audit run",
)
async def get_continuity_audit_run(
    project_id: str,
    run_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: UserModel = Depends(get_current_user),
):
    run = await db.get(ContinuityAuditRunModel, run_id)
    if not run or run.project_id != project_id:
        raise NotFoundError(f"Continuity audit run '{run_id}' not found")
    return ApiResponse(
        success=True,
        data=ContinuityAuditRunResponse.model_validate(run),
    )


@router.post(
    "/projects/{project_id}/continuity/audit/{run_id}/cancel",
    response_model=ApiResponse[ContinuityAuditRunResponse],
    summary="Cancel an in-flight continuity audit run",
)
async def cancel_continuity_audit_run(
    project_id: str,
    run_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: UserModel = Depends(get_current_user),
):
    run = await ContinuityJobService.cancel_run(
        project_id=project_id,
        run_id=run_id,
        db=db,
    )
    return ApiResponse(
        success=True,
        data=ContinuityAuditRunResponse.model_validate(run),
        message="Continuity audit cancelled",
    )


@router.get(
    "/projects/{project_id}/continuity/issues",
    response_model=ApiResponse[ContinuityIssueListResponse],
    summary="List continuity issues for a project with summary counts",
)
async def list_continuity_issues(
    project_id: str,
    category: str | None = Query(default=None),
    severity: str | None = Query(default=None),
    status_filter: str | None = Query(default="open", alias="status"),
    character_id: str | None = Query(default=None),
    chapter_number: int | None = Query(default=None, ge=1),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
    current_user: UserModel = Depends(get_current_user),
):
    # Compute summary counts across all project issues
    all_stmt = select(
        ContinuityIssueModel.status,
        ContinuityIssueModel.category,
        ContinuityIssueModel.severity,
    ).where(ContinuityIssueModel.project_id == project_id)
    all_meta = (await db.execute(all_stmt)).all()

    status_counter = Counter(r.status for r in all_meta)
    open_cat_counter = Counter(r.category for r in all_meta if r.status == "open")
    open_sev_counter = Counter(r.severity for r in all_meta if r.status == "open")

    counts = ContinuityIssueSummaryCounts(
        total=len(all_meta),
        open=status_counter.get("open", 0),
        resolved=status_counter.get("resolved", 0),
        dismissed=status_counter.get("dismissed", 0),
        by_category={
            "identity": open_cat_counter.get("identity", 0),
            "gender": open_cat_counter.get("gender", 0),
            "relationship": open_cat_counter.get("relationship", 0),
            "attribution": open_cat_counter.get("attribution", 0),
        },
        by_severity={
            "error": open_sev_counter.get("error", 0),
            "warning": open_sev_counter.get("warning", 0),
            "info": open_sev_counter.get("info", 0),
        },
    )

    stmt = select(ContinuityIssueModel).where(ContinuityIssueModel.project_id == project_id)
    if status_filter and status_filter != "all":
        stmt = stmt.where(ContinuityIssueModel.status == status_filter)
    if category and category != "all":
        stmt = stmt.where(ContinuityIssueModel.category == category)
    if severity and severity != "all":
        stmt = stmt.where(ContinuityIssueModel.severity == severity)
    if character_id:
        stmt = stmt.where(
            (ContinuityIssueModel.character_id == character_id)
            | (ContinuityIssueModel.secondary_character_id == character_id)
        )
    if chapter_number is not None:
        stmt = stmt.where(ContinuityIssueModel.chapter_number == chapter_number)

    # Order errors first, then warnings, then info, then chapter_number
    stmt = (
        stmt.order_by(
            ContinuityIssueModel.severity.asc(),
            ContinuityIssueModel.chapter_number.asc().nulls_last(),
            desc(ContinuityIssueModel.updated_at),
        )
        .limit(limit)
        .offset(offset)
    )
    rows = list((await db.execute(stmt)).scalars().all())
    # Explicit severity priority sort (error < warning < info)
    sev_rank = {"error": 0, "warning": 1, "info": 2}
    rows.sort(key=lambda r: (sev_rank.get(r.severity, 3), r.chapter_number or 999_999))

    return ApiResponse(
        success=True,
        data=ContinuityIssueListResponse(
            items=[ContinuityIssueResponse.model_validate(r) for r in rows],
            counts=counts,
            limit=limit,
            offset=offset,
        ),
    )


@router.post(
    "/projects/{project_id}/continuity/issues/{issue_id}/resolve",
    response_model=ApiResponse[ContinuityResolveIssueResponse],
    summary="Apply a 1-click fix and resolve a continuity issue",
)
async def resolve_continuity_issue(
    project_id: str,
    issue_id: str,
    payload: ContinuityResolveIssueSchema = ContinuityResolveIssueSchema(),
    db: AsyncSession = Depends(get_db),
    current_user: UserModel = Depends(get_current_user),
):
    result = await ContinuityResolverService.resolve_issue(
        project_id=project_id,
        issue_id=issue_id,
        payload=payload,
        db=db,
    )
    return ApiResponse(
        success=True,
        data=result,
        message=result.message,
    )


@router.post(
    "/projects/{project_id}/continuity/issues/{issue_id}/dismiss",
    response_model=ApiResponse[ContinuityIssueResponse],
    summary="Dismiss a continuity issue (remembered across future scans)",
)
async def dismiss_continuity_issue(
    project_id: str,
    issue_id: str,
    payload: ContinuityDismissIssueSchema = ContinuityDismissIssueSchema(),
    db: AsyncSession = Depends(get_db),
    current_user: UserModel = Depends(get_current_user),
):
    issue = await ContinuityResolverService.dismiss_issue(
        project_id=project_id,
        issue_id=issue_id,
        note=payload.note,
        db=db,
    )
    return ApiResponse(
        success=True,
        data=issue,
        message="Continuity issue dismissed",
    )


@router.post(
    "/projects/{project_id}/continuity/issues/{issue_id}/reopen",
    response_model=ApiResponse[ContinuityIssueResponse],
    summary="Reopen a previously dismissed or resolved continuity issue",
)
async def reopen_continuity_issue(
    project_id: str,
    issue_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: UserModel = Depends(get_current_user),
):
    issue = await ContinuityResolverService.reopen_issue(
        project_id=project_id,
        issue_id=issue_id,
        db=db,
    )
    return ApiResponse(
        success=True,
        data=issue,
        message="Continuity issue reopened",
    )


@router.get(
    "/projects/{project_id}/continuity/facts",
    response_model=ApiResponse[ContinuityFactListResponse],
    summary="List extracted cross-chapter continuity facts for a project",
)
async def list_continuity_facts(
    project_id: str,
    fact_type: str | None = Query(default=None),
    character_id: str | None = Query(default=None),
    limit: int = Query(default=200, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
    current_user: UserModel = Depends(get_current_user),
):
    base = select(ContinuityFactModel).where(ContinuityFactModel.project_id == project_id)
    if fact_type and fact_type != "all":
        base = base.where(ContinuityFactModel.fact_type == fact_type)
    if character_id:
        base = base.where(
            (ContinuityFactModel.subject_character_id == character_id)
            | (ContinuityFactModel.object_character_id == character_id)
        )

    total_stmt = select(func.count()).select_from(base.subquery())
    total = int((await db.execute(total_stmt)).scalar() or 0)

    rows_stmt = (
        base.order_by(
            ContinuityFactModel.chapter_number.asc(), ContinuityFactModel.created_at.asc()
        )
        .limit(limit)
        .offset(offset)
    )
    rows = list((await db.execute(rows_stmt)).scalars().all())
    return ApiResponse(
        success=True,
        data=ContinuityFactListResponse(
            items=[ContinuityFactResponse.model_validate(r) for r in rows],
            total=total,
        ),
    )
