from app.api.deps import get_current_user
from app.core.tts_catalog import TTS_MODELS_CATALOG
from app.db.session import get_db
from app.models.user import UserModel
from app.schemas.pronunciation_lab import (
    AuditApplyRequest,
    AuditApplyResponse,
    AuditBulkApproveRequest,
    AuditItemDecisionRequest,
    AuditJobResponse,
    G2PInspectRequest,
    G2PInspectResponse,
    GlossaryAttachRequest,
    GlossaryCreateSchema,
    GlossaryEntryCreateSchema,
    GlossaryEntryResponse,
    GlossaryEntryUpdateSchema,
    GlossaryImportRequest,
    GlossaryResponse,
    GlossaryUpdateSchema,
    NovelAuditStartRequest,
    PronunciationAuditionRequest,
    PronunciationAuditionResponse,
    PronunciationSuggestRequest,
    PronunciationSuggestResponse,
)
from app.services.pronunciation_lab import (
    GlossaryService,
    PronunciationAuditService,
    PronunciationLabService,
)
from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from novelova_core.models import ApiResponse
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter()


# ── Sandbox: G2P, AI Suggest, Live Audition, Engines ─────────────────────────


@router.get(
    "/engines",
    response_model=ApiResponse[list[dict]],
    summary="List available TTS engines for pronunciation auditioning",
)
async def list_engines(
    current_user: UserModel = Depends(get_current_user),
):
    engines = [
        {
            "id": spec.id,
            "name": spec.name,
            "description": spec.description,
            "is_default": spec.is_default,
            "supports_ipa_native": "kokoro" in spec.id.lower(),
        }
        for spec in TTS_MODELS_CATALOG.values()
    ]
    return ApiResponse(success=True, data=engines)


@router.post(
    "/g2p",
    response_model=ApiResponse[G2PInspectResponse],
    summary="Inspect text tokens for IPA, CMU phonemes, stress, OOV and heteronyms",
)
async def inspect_g2p(
    dto: G2PInspectRequest,
    current_user: UserModel = Depends(get_current_user),
):
    data = PronunciationLabService.inspect_text(dto.text, dto.target_engine)
    return ApiResponse(success=True, data=data)


@router.post(
    "/suggest",
    response_model=ApiResponse[PronunciationSuggestResponse],
    summary="Generate TTS-friendly phonetic respelling & IPA suggestions",
)
async def suggest_pronunciations(
    dto: PronunciationSuggestRequest,
    current_user: UserModel = Depends(get_current_user),
):
    data = await PronunciationLabService.suggest_pronunciations(dto)
    return ApiResponse(success=True, data=data)


@router.post(
    "/audition",
    response_model=ApiResponse[PronunciationAuditionResponse],
    summary="Synthesize Before vs. After audio clips for instant pronunciation verification",
)
async def audition_pronunciation(
    dto: PronunciationAuditionRequest,
    current_user: UserModel = Depends(get_current_user),
):
    data = PronunciationLabService.audition(dto)
    return ApiResponse(success=True, data=data)


# ── Reusable Glossaries ──────────────────────────────────────────────────────


@router.get(
    "/glossaries",
    response_model=ApiResponse[list[GlossaryResponse]],
    summary="List reusable pronunciation glossaries owned by the current user",
)
async def list_glossaries(
    db: AsyncSession = Depends(get_db),
    current_user: UserModel = Depends(get_current_user),
):
    data = await GlossaryService.list_glossaries(current_user.id, db)
    return ApiResponse(success=True, data=data)


@router.post(
    "/glossaries",
    response_model=ApiResponse[GlossaryResponse],
    summary="Create a new reusable pronunciation glossary",
)
async def create_glossary(
    dto: GlossaryCreateSchema,
    db: AsyncSession = Depends(get_db),
    current_user: UserModel = Depends(get_current_user),
):
    data = await GlossaryService.create_glossary(current_user.id, dto, db)
    return ApiResponse(success=True, data=data, message=f"Glossary '{data.name}' created")


@router.get(
    "/glossaries/{glossary_id}",
    response_model=ApiResponse[GlossaryResponse],
    summary="Get a single pronunciation glossary with entries",
)
async def get_glossary(
    glossary_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: UserModel = Depends(get_current_user),
):
    data = await GlossaryService.get_glossary(glossary_id, current_user.id, db)
    return ApiResponse(success=True, data=data)


@router.patch(
    "/glossaries/{glossary_id}",
    response_model=ApiResponse[GlossaryResponse],
    summary="Update glossary metadata",
)
async def update_glossary(
    glossary_id: str,
    dto: GlossaryUpdateSchema,
    db: AsyncSession = Depends(get_db),
    current_user: UserModel = Depends(get_current_user),
):
    data = await GlossaryService.update_glossary(glossary_id, current_user.id, dto, db)
    return ApiResponse(success=True, data=data)


@router.delete(
    "/glossaries/{glossary_id}",
    response_model=ApiResponse[None],
    summary="Delete a reusable glossary",
)
async def delete_glossary(
    glossary_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: UserModel = Depends(get_current_user),
):
    await GlossaryService.delete_glossary(glossary_id, current_user.id, db)
    return ApiResponse(success=True, data=None, message="Glossary deleted")


@router.post(
    "/glossaries/{glossary_id}/entries",
    response_model=ApiResponse[GlossaryEntryResponse],
    summary="Add a pronunciation entry to a glossary",
)
async def add_glossary_entry(
    glossary_id: str,
    dto: GlossaryEntryCreateSchema,
    db: AsyncSession = Depends(get_db),
    current_user: UserModel = Depends(get_current_user),
):
    data = await GlossaryService.add_entry(glossary_id, current_user.id, dto, db)
    return ApiResponse(success=True, data=data, message=f"Saved '{data.phrase}'")


@router.patch(
    "/glossaries/{glossary_id}/entries/{entry_id}",
    response_model=ApiResponse[GlossaryEntryResponse],
    summary="Update a glossary entry",
)
async def update_glossary_entry(
    glossary_id: str,
    entry_id: str,
    dto: GlossaryEntryUpdateSchema,
    db: AsyncSession = Depends(get_db),
    current_user: UserModel = Depends(get_current_user),
):
    data = await GlossaryService.update_entry(glossary_id, entry_id, current_user.id, dto, db)
    return ApiResponse(success=True, data=data)


@router.delete(
    "/glossaries/{glossary_id}/entries/{entry_id}",
    response_model=ApiResponse[None],
    summary="Delete a glossary entry",
)
async def delete_glossary_entry(
    glossary_id: str,
    entry_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: UserModel = Depends(get_current_user),
):
    await GlossaryService.delete_entry(glossary_id, entry_id, current_user.id, db)
    return ApiResponse(success=True, data=None, message="Entry deleted")


@router.post(
    "/glossaries/{glossary_id}/import",
    response_model=ApiResponse[GlossaryResponse],
    summary="Bulk import entries into a glossary",
)
async def import_glossary_entries(
    glossary_id: str,
    dto: GlossaryImportRequest,
    db: AsyncSession = Depends(get_db),
    current_user: UserModel = Depends(get_current_user),
):
    data = await GlossaryService.import_entries(glossary_id, current_user.id, dto, db)
    return ApiResponse(success=True, data=data, message="Entries imported")


@router.get(
    "/glossaries/{glossary_id}/export/pls",
    summary="Export glossary as W3C Pronunciation Lexicon Specification (.pls XML)",
)
async def export_glossary_pls(
    glossary_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: UserModel = Depends(get_current_user),
):
    xml_body = await GlossaryService.export_pls_xml(glossary_id, current_user.id, db)
    return Response(
        content=xml_body,
        media_type="application/pls+xml",
        headers={"Content-Disposition": f'attachment; filename="glossary-{glossary_id[:8]}.pls"'},
    )


@router.post(
    "/glossaries/{glossary_id}/attach",
    response_model=ApiResponse[dict],
    summary="Attach a reusable glossary to a project and sync rules",
)
async def attach_glossary_to_project(
    glossary_id: str,
    dto: GlossaryAttachRequest,
    db: AsyncSession = Depends(get_db),
    current_user: UserModel = Depends(get_current_user),
):
    data = await GlossaryService.attach_to_project(glossary_id, current_user.id, dto, db)
    return ApiResponse(
        success=True,
        data=data,
        message=f"Attached glossary and synced {data['synced_rules_count']} rules",
    )


# ── Full-Novel Pronunciation Audit ───────────────────────────────────────────


@router.post(
    "/audits",
    response_model=ApiResponse[AuditJobResponse],
    summary="Start a full-novel pronunciation audit (deterministic OOV scan + batched LLM director)",
)
async def start_novel_audit(
    dto: NovelAuditStartRequest,
    run_inline: bool = Query(default=False, description="Run synchronously for tests/small novels"),
    db: AsyncSession = Depends(get_db),
    current_user: UserModel = Depends(get_current_user),
):
    data = await PronunciationAuditService.start_audit(
        current_user.id, dto, db, run_inline=run_inline
    )
    return ApiResponse(success=True, data=data, message="Full-novel pronunciation audit started")


@router.get(
    "/audits",
    response_model=ApiResponse[list[AuditJobResponse]],
    summary="List recent full-novel pronunciation audits",
)
async def list_novel_audits(
    project_id: str | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
    current_user: UserModel = Depends(get_current_user),
):
    data = await PronunciationAuditService.list_audits(current_user.id, project_id, db)
    return ApiResponse(success=True, data=data)


@router.get(
    "/audits/{audit_id}",
    response_model=ApiResponse[AuditJobResponse],
    summary="Get full-novel audit status and candidate items",
)
async def get_novel_audit(
    audit_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: UserModel = Depends(get_current_user),
):
    data = await PronunciationAuditService.get_audit(audit_id, current_user.id, db)
    return ApiResponse(success=True, data=data)


@router.patch(
    "/audits/{audit_id}/items/{item_id}",
    response_model=ApiResponse[AuditJobResponse],
    summary="Approve, skip, or edit a single audit candidate",
)
async def update_audit_item(
    audit_id: str,
    item_id: str,
    dto: AuditItemDecisionRequest,
    db: AsyncSession = Depends(get_db),
    current_user: UserModel = Depends(get_current_user),
):
    data = await PronunciationAuditService.update_item_decision(
        audit_id, item_id, current_user.id, dto, db
    )
    return ApiResponse(success=True, data=data)


@router.post(
    "/audits/{audit_id}/bulk-approve",
    response_model=ApiResponse[AuditJobResponse],
    summary="Bulk-approve high-confidence or all pending audit items",
)
async def bulk_approve_audit(
    audit_id: str,
    dto: AuditBulkApproveRequest,
    db: AsyncSession = Depends(get_db),
    current_user: UserModel = Depends(get_current_user),
):
    data = await PronunciationAuditService.bulk_approve(audit_id, current_user.id, dto, db)
    return ApiResponse(success=True, data=data, message="Bulk-approved pending items")


@router.post(
    "/audits/{audit_id}/apply",
    response_model=ApiResponse[AuditApplyResponse],
    summary="Apply approved audit rules to the project and optionally save to a reusable glossary",
)
async def apply_novel_audit(
    audit_id: str,
    dto: AuditApplyRequest,
    db: AsyncSession = Depends(get_db),
    current_user: UserModel = Depends(get_current_user),
):
    data = await PronunciationAuditService.apply_audit(audit_id, current_user.id, dto, db)
    return ApiResponse(
        success=True,
        data=data,
        message=f"Applied {data.rules_created + data.rules_updated} pronunciation rules",
    )
