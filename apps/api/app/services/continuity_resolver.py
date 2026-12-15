"""1-Click Continuity Issue Resolution Service.

Executes structured fix actions by delegating to existing CharacterService and
ScriptSegment updates so aliases, dialogue counts, and speaker links stay
strictly consistent across the project.
"""

from __future__ import annotations

from datetime import UTC, datetime

from app.models.chapter import ScriptSegmentModel
from app.models.character import CharacterModel
from app.models.continuity import ContinuityIssueModel
from app.schemas.character import CharacterMergeSchema, CharacterUpdateSchema
from app.schemas.continuity import (
    ContinuityIssueResponse,
    ContinuityResolveIssueResponse,
    ContinuityResolveIssueSchema,
)
from app.services.character import CharacterService
from novelova_core.exceptions import NotFoundError, ValidationError
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession


class ContinuityResolverService:
    @classmethod
    async def resolve_issue(
        cls,
        *,
        project_id: str,
        issue_id: str,
        payload: ContinuityResolveIssueSchema,
        db: AsyncSession,
    ) -> ContinuityResolveIssueResponse:
        issue = await db.get(ContinuityIssueModel, issue_id)
        if not issue or issue.project_id != project_id:
            raise NotFoundError(f"Continuity issue '{issue_id}' not found in project")

        action = (
            payload.action_override.model_dump()
            if payload.action_override is not None
            else issue.suggested_action_json
        )
        action_applied: str | None = None
        affected_count = 1
        message = "Continuity issue marked as resolved."

        if payload.apply_suggested_action and isinstance(action, dict):
            action_type = action.get("type")
            params = action.get("params") or {}

            if action_type == "merge_characters":
                source_id = str(params.get("source_character_id") or "")
                target_id = str(params.get("target_character_id") or "")
                if not source_id or not target_id:
                    raise ValidationError(
                        "merge_characters requires source_character_id and target_character_id"
                    )
                merged = await CharacterService.merge_characters(
                    project_id,
                    CharacterMergeSchema(
                        source_character_id=source_id,
                        target_character_id=target_id,
                    ),
                    db,
                )
                action_applied = "merge_characters"
                message = f"Merged character into '{merged.name}' and resolved issue."

                # Cascade resolve any other open identity issues referencing the removed source character
                now = datetime.now(UTC)
                sib_stmt = select(ContinuityIssueModel).where(
                    ContinuityIssueModel.project_id == project_id,
                    ContinuityIssueModel.status == "open",
                    ContinuityIssueModel.id != issue.id,
                    (
                        (ContinuityIssueModel.character_id == source_id)
                        | (ContinuityIssueModel.secondary_character_id == source_id)
                    ),
                )
                siblings = list((await db.execute(sib_stmt)).scalars().all())
                for sib in siblings:
                    sib.status = "resolved"
                    sib.resolved_at = now
                    sib.resolution_note = (
                        f"Auto-resolved after merging character into '{merged.name}'."
                    )
                    affected_count += 1

            elif action_type == "update_character_gender":
                character_id = str(params.get("character_id") or issue.character_id or "")
                gender = str(params.get("gender") or "").strip().lower()
                if not character_id or gender not in ("male", "female", "neutral", "narrator"):
                    raise ValidationError(
                        "update_character_gender requires valid character_id and gender"
                    )
                updated_char = await CharacterService.update_character(
                    project_id,
                    character_id,
                    CharacterUpdateSchema(gender=gender),
                    db,
                )
                # Sync speaker_gender on all segments linked to this character
                await db.execute(
                    update(ScriptSegmentModel)
                    .where(ScriptSegmentModel.character_id == character_id)
                    .values(speaker_gender=gender)
                )
                action_applied = "update_character_gender"
                message = f"Updated '{updated_char.name}' gender to '{gender}' across segments."

            elif action_type == "sync_segment_gender":
                character_id = str(params.get("character_id") or issue.character_id or "")
                gender = str(params.get("gender") or "").strip().lower()
                segment_ids = params.get("segment_ids") or []
                if gender not in ("male", "female", "neutral", "narrator"):
                    raise ValidationError("sync_segment_gender requires a valid gender")
                if segment_ids:
                    await db.execute(
                        update(ScriptSegmentModel)
                        .where(ScriptSegmentModel.id.in_(segment_ids))
                        .values(speaker_gender=gender)
                    )
                elif character_id:
                    await db.execute(
                        update(ScriptSegmentModel)
                        .where(ScriptSegmentModel.character_id == character_id)
                        .values(speaker_gender=gender)
                    )
                action_applied = "sync_segment_gender"
                message = f"Synchronized segment speaker_gender to '{gender}'."

            elif action_type == "reassign_segment_speaker":
                segment_id = str(params.get("segment_id") or issue.segment_id or "")
                new_speaker = str(params.get("speaker") or "").strip()
                new_char_id = params.get("character_id")
                if not segment_id or not new_speaker:
                    raise ValidationError(
                        "reassign_segment_speaker requires segment_id and speaker"
                    )

                seg = await db.get(ScriptSegmentModel, segment_id)
                if not seg:
                    raise NotFoundError(f"Script segment '{segment_id}' not found")

                target_char: CharacterModel | None = None
                if new_char_id:
                    target_char = await db.get(CharacterModel, str(new_char_id))
                if not target_char:
                    char_stmt = select(CharacterModel).where(
                        CharacterModel.project_id == project_id,
                        CharacterModel.name == new_speaker,
                    )
                    target_char = (await db.execute(char_stmt)).scalars().first()

                seg.speaker = target_char.name if target_char else new_speaker
                if target_char:
                    seg.character_id = target_char.id
                    seg.speaker_gender = target_char.gender
                action_applied = "reassign_segment_speaker"
                message = f"Reassigned segment speaker to '{seg.speaker}'."

        issue.status = "resolved"
        issue.resolved_at = datetime.now(UTC)
        if payload.note:
            issue.resolution_note = payload.note
        elif action_applied and not issue.resolution_note:
            issue.resolution_note = f"Resolved via {action_applied}"

        await db.commit()
        await db.refresh(issue)

        return ContinuityResolveIssueResponse(
            issue=ContinuityIssueResponse.model_validate(issue),
            action_applied=action_applied,
            affected_issues_count=affected_count,
            message=message,
        )

    @classmethod
    async def dismiss_issue(
        cls,
        *,
        project_id: str,
        issue_id: str,
        note: str | None,
        db: AsyncSession,
    ) -> ContinuityIssueResponse:
        issue = await db.get(ContinuityIssueModel, issue_id)
        if not issue or issue.project_id != project_id:
            raise NotFoundError(f"Continuity issue '{issue_id}' not found in project")
        issue.status = "dismissed"
        issue.resolved_at = datetime.now(UTC)
        if note:
            issue.resolution_note = note
        await db.commit()
        await db.refresh(issue)
        return ContinuityIssueResponse.model_validate(issue)

    @classmethod
    async def reopen_issue(
        cls,
        *,
        project_id: str,
        issue_id: str,
        db: AsyncSession,
    ) -> ContinuityIssueResponse:
        issue = await db.get(ContinuityIssueModel, issue_id)
        if not issue or issue.project_id != project_id:
            raise NotFoundError(f"Continuity issue '{issue_id}' not found in project")
        issue.status = "open"
        issue.resolved_at = None
        await db.commit()
        await db.refresh(issue)
        return ContinuityIssueResponse.model_validate(issue)
