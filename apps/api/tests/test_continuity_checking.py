import asyncio
import uuid
from unittest.mock import AsyncMock, patch

from app.core.config import settings
from app.db.session import get_session_factory
from app.models.chapter import ChapterModel, ScriptSegmentModel
from app.models.character import CharacterModel
from app.models.continuity import ContinuityFactModel
from app.models.project import ProjectModel
from app.models.user import UserModel
from app.models.voice import VoiceModel
from app.schemas.continuity import (
    ContinuityAuditStartSchema,
    LLMAdjudicationBatchSchema,
    LLMAdjudicationDecisionSchema,
)
from app.services.continuity_jobs import ContinuityJobService
from sqlalchemy import select


def _auth_headers(client) -> dict[str, str]:
    resp = client.post(
        "/api/v1/auth/login",
        json={
            "email": settings.FIRST_USER_EMAIL,
            "password": settings.FIRST_USER_PASSWORD,
        },
    )
    assert resp.status_code == 200, resp.text
    token = resp.json()["data"]["access_token"]
    return {"Authorization": f"Bearer {token}"}


async def _seed_continuity_project() -> dict[str, str]:
    factory = get_session_factory()
    async with factory() as db:
        user = (await db.execute(select(UserModel).limit(1))).scalars().first()
        assert user is not None

        project = ProjectModel(
            id=str(uuid.uuid4()),
            title="Continuity Test Novel",
            user_id=user.id,
            status="tagged",
        )
        db.add(project)
        await db.flush()

        # Voices for voice-gender mismatch check
        female_voice = VoiceModel(
            id=str(uuid.uuid4()),
            user_id=user.id,
            project_id=project.id,
            name="Lyric Soprano",
            gender="female",
            audio_storage_key="voices/test_female.wav",
        )
        db.add(female_voice)
        await db.flush()

        # Characters
        deculein = CharacterModel(
            id=str(uuid.uuid4()),
            project_id=project.id,
            name="Deculein",
            slug="deculein",
            gender="male",
            dialogue_count=50,
            assigned_voice_id=female_voice.id,  # Triggers GENDER_VOICE_MISMATCH
            aliases=["Professor"],
            dossier={
                "relationships": [
                    {"character": "Julie", "relation": "older sister"},
                    {"character": "Julie", "relation": "mother"},
                ]
            },
        )
        lord_deculein = CharacterModel(
            id=str(uuid.uuid4()),
            project_id=project.id,
            name="Lord Deculein",
            slug="lord-deculein",
            gender="male",
            dialogue_count=3,
            aliases=[],
        )
        yeriel = CharacterModel(
            id=str(uuid.uuid4()),
            project_id=project.id,
            name="Yeriel",
            slug="yeriel",
            gender="female",
            dialogue_count=20,
            aliases=["Head Maid"],
        )
        yerial = CharacterModel(
            id=str(uuid.uuid4()),
            project_id=project.id,
            name="Yerial",
            slug="yerial",
            gender="female",
            dialogue_count=2,
            aliases=[
                "Head Maid"
            ],  # Triggers IDENTITY_TRANSLITERATION_DRIFT + IDENTITY_ALIAS_COLLISION
        )
        julie = CharacterModel(
            id=str(uuid.uuid4()),
            project_id=project.id,
            name="Julie",
            slug="julie",
            gender="male",  # Deliberately wrong; narration uses "she/her" -> GENDER_NARRATION_PRONOUN_CONFLICT
            dialogue_count=15,
            aliases=[],
        )
        ghost = CharacterModel(
            id=str(uuid.uuid4()),
            project_id=project.id,
            name="Gideon",
            slug="gideon",
            gender="male",
            dialogue_count=5,
            aliases=[],
        )
        db.add_all([deculein, lord_deculein, yeriel, yerial, julie, ghost])
        await db.flush()

        # Chapter 1 with rich continuity anomalies
        ch1 = ChapterModel(
            id=str(uuid.uuid4()),
            project_id=project.id,
            chapter_number=1,
            title="Chapter 1: The Hall",
            order_index=0,
            status="tagged",
        )
        db.add(ch1)
        await db.flush()

        chain_id = str(uuid.uuid4())
        segs = [
            # Long enough narration (>200 chars) so ghost-speaker check activates; mentions Deculein, Yeriel, Julie (NOT Gideon)
            ScriptSegmentModel(
                id=str(uuid.uuid4()),
                chapter_id=ch1.id,
                order_index=0,
                text=(
                    "The grand hall was quiet as Deculein stepped onto the marble floor. "
                    "Nearby, Yeriel adjusted the silver candlesticks while waiting for the evening guests to arrive. "
                    "A gentle breeze swept through the tall arched windows and stirred the velvet curtains."
                ),
                delivery_type="narration",
                is_dialogue=False,
                speaker="Narrator",
            ),
            # Segment gender conflict: Deculein is male, tagged female
            ScriptSegmentModel(
                id=str(uuid.uuid4()),
                chapter_id=ch1.id,
                order_index=1,
                text='"Prepare the carriage at once."',
                delivery_type="dialogue",
                is_dialogue=True,
                speaker="Deculein",
                speaker_gender="female",
                character_id=deculein.id,
            ),
            # Narration pronoun conflict for Julie (set male, narration says she/her)
            ScriptSegmentModel(
                id=str(uuid.uuid4()),
                chapter_id=ch1.id,
                order_index=2,
                text="Julie lowered her gaze and brushed a strand of hair behind her ear.",
                delivery_type="narration",
                is_dialogue=False,
                speaker="Narrator",
            ),
            ScriptSegmentModel(
                id=str(uuid.uuid4()),
                chapter_id=ch1.id,
                order_index=3,
                text='"I understand."',
                delivery_type="dialogue",
                is_dialogue=True,
                speaker="Julie",
                speaker_gender="male",
                character_id=julie.id,
            ),
            # Ping-pong chain with broken alternation (Deculein -> Yeriel -> Yeriel)
            ScriptSegmentModel(
                id=str(uuid.uuid4()),
                chapter_id=ch1.id,
                order_index=4,
                text='"Did the letter arrive?"',
                delivery_type="dialogue",
                is_dialogue=True,
                dialogue_chain_id=chain_id,
                speaker="Deculein",
                speaker_gender="male",
                character_id=deculein.id,
            ),
            ScriptSegmentModel(
                id=str(uuid.uuid4()),
                chapter_id=ch1.id,
                order_index=5,
                text='"Yes, it came at dawn."',
                delivery_type="dialogue",
                is_dialogue=True,
                dialogue_chain_id=chain_id,
                speaker="Yeriel",
                speaker_gender="female",
                character_id=yeriel.id,
            ),
            ScriptSegmentModel(
                id=str(uuid.uuid4()),
                chapter_id=ch1.id,
                order_index=6,
                text='"Bring it to my study immediately."',
                delivery_type="dialogue",
                is_dialogue=True,
                dialogue_chain_id=chain_id,
                speaker="Yeriel",  # Repeated speaker in 2-person chain!
                speaker_gender="female",
                character_id=yeriel.id,
            ),
            # Vocative collision: opens with "Deculein, wait!" yet attributed to Deculein
            ScriptSegmentModel(
                id=str(uuid.uuid4()),
                chapter_id=ch1.id,
                order_index=7,
                text='"Deculein, wait! You forgot your coat."',
                delivery_type="dialogue",
                is_dialogue=True,
                speaker="Deculein",
                speaker_gender="male",
                character_id=deculein.id,
            ),
            # POV Narrator leak on spoken dialogue
            ScriptSegmentModel(
                id=str(uuid.uuid4()),
                chapter_id=ch1.id,
                order_index=8,
                text='"Where did everyone go?"',
                delivery_type="dialogue",
                is_dialogue=True,
                is_internal_thought=False,
                speaker="Narrator",
                speaker_gender="neutral",
            ),
            # Ghost speaker: Gideon speaks without ever appearing in Ch. 1 text
            ScriptSegmentModel(
                id=str(uuid.uuid4()),
                chapter_id=ch1.id,
                order_index=9,
                text='"Open the gate!"',
                delivery_type="dialogue",
                is_dialogue=True,
                speaker="Gideon",
                speaker_gender="male",
                character_id=ghost.id,
            ),
        ]
        db.add_all(segs)

        # Persisted fact ledger contradiction across chapters
        db.add_all(
            [
                ContinuityFactModel(
                    project_id=project.id,
                    subject_character_id=yeriel.id,
                    subject_name="Yeriel",
                    fact_type="relationship",
                    predicate="is_sister_of",
                    object_value="Deculein",
                    object_character_id=deculein.id,
                    chapter_id=ch1.id,
                    chapter_number=1,
                    evidence_quote="Yeriel was Deculein's younger sister.",
                    source="llm_deep",
                    confidence=0.95,
                ),
                ContinuityFactModel(
                    project_id=project.id,
                    subject_character_id=yeriel.id,
                    subject_name="Yeriel",
                    fact_type="relationship",
                    predicate="is_aunt_of",
                    object_value="Deculein",
                    object_character_id=deculein.id,
                    chapter_id=ch1.id,
                    chapter_number=12,
                    evidence_quote="Yeriel smiled warmly as Deculein's aunt.",
                    source="llm_deep",
                    confidence=0.92,
                ),
            ]
        )

        await db.commit()
        return {
            "project_id": project.id,
            "user_id": user.id,
            "deculein_id": deculein.id,
            "lord_deculein_id": lord_deculein.id,
            "julie_id": julie.id,
            "pingpong_seg_id": segs[6].id,
        }


def test_deterministic_continuity_engine_and_resolutions(client):
    seeded = asyncio.run(_seed_continuity_project())
    project_id = seeded["project_id"]
    headers = _auth_headers(client)

    # 1. Run deterministic audit inline
    async def _run_scan():
        factory = get_session_factory()
        async with factory() as db:
            return await ContinuityJobService.execute_run_inline(
                project_id=project_id,
                user_id=seeded["user_id"],
                payload=ContinuityAuditStartSchema(mode="deterministic"),
                db=db,
            )

    run = asyncio.run(_run_scan())
    assert run.status == "completed"
    assert run.chapters_scanned == 1
    assert run.segments_scanned == 10
    assert run.issues_found >= 8

    # 2. Fetch issues via API and verify all 4 categories fired
    resp = client.get(f"/api/v1/projects/{project_id}/continuity/issues", headers=headers)
    assert resp.status_code == 200, resp.text
    payload = resp.json()["data"]
    rule_codes = {item["rule_code"] for item in payload["items"]}

    assert "IDENTITY_ALIAS_SPLIT" in rule_codes
    assert "IDENTITY_TRANSLITERATION_DRIFT" in rule_codes
    assert "IDENTITY_ALIAS_COLLISION" in rule_codes
    assert "GENDER_VOICE_MISMATCH" in rule_codes
    assert "GENDER_SEGMENT_CONFLICT" in rule_codes
    assert "GENDER_NARRATION_PRONOUN_CONFLICT" in rule_codes
    assert "ATTR_PINGPONG_PARITY" in rule_codes
    assert "ATTR_VOCATIVE_COLLISION" in rule_codes
    assert "ATTR_POV_NARRATOR_LEAK" in rule_codes
    assert "ATTR_GHOST_SPEAKER" in rule_codes
    assert "REL_DOSSIER_CONTRADICTION" in rule_codes
    assert "REL_FACT_CONFLICT" in rule_codes

    # 3. Dismiss an issue and verify it stays dismissed across re-scans
    ghost_issue = next(i for i in payload["items"] if i["rule_code"] == "ATTR_GHOST_SPEAKER")
    dis_resp = client.post(
        f"/api/v1/projects/{project_id}/continuity/issues/{ghost_issue['id']}/dismiss",
        json={"note": "Speaking via radio comms"},
        headers=headers,
    )
    assert dis_resp.status_code == 200
    assert dis_resp.json()["data"]["status"] == "dismissed"

    # Re-run deterministic scan
    asyncio.run(_run_scan())
    open_resp = client.get(
        f"/api/v1/projects/{project_id}/continuity/issues?status=open",
        headers=headers,
    )
    open_ids = {i["id"] for i in open_resp.json()["data"]["items"]}
    assert ghost_issue["id"] not in open_ids

    # Reopen dismissed issue
    reopen_resp = client.post(
        f"/api/v1/projects/{project_id}/continuity/issues/{ghost_issue['id']}/reopen",
        headers=headers,
    )
    assert reopen_resp.status_code == 200
    assert reopen_resp.json()["data"]["status"] == "open"

    # 4. 1-Click Resolve: Merge characters (Lord Deculein -> Deculein)
    alias_issue = next(i for i in payload["items"] if i["rule_code"] == "IDENTITY_ALIAS_SPLIT")
    merge_resp = client.post(
        f"/api/v1/projects/{project_id}/continuity/issues/{alias_issue['id']}/resolve",
        json={"apply_suggested_action": True},
        headers=headers,
    )
    assert merge_resp.status_code == 200, merge_resp.text
    assert merge_resp.json()["data"]["action_applied"] == "merge_characters"
    assert merge_resp.json()["data"]["issue"]["status"] == "resolved"

    # 5. 1-Click Resolve: Update character gender (Julie -> female)
    julie_gender_issue = next(
        i for i in payload["items"] if i["rule_code"] == "GENDER_NARRATION_PRONOUN_CONFLICT"
    )
    gender_resp = client.post(
        f"/api/v1/projects/{project_id}/continuity/issues/{julie_gender_issue['id']}/resolve",
        json={"apply_suggested_action": True},
        headers=headers,
    )
    assert gender_resp.status_code == 200, gender_resp.text
    assert gender_resp.json()["data"]["action_applied"] == "update_character_gender"

    # 6. 1-Click Resolve: Reassign speaker on ping-pong break
    pingpong_issue = next(i for i in payload["items"] if i["rule_code"] == "ATTR_PINGPONG_PARITY")
    reassign_resp = client.post(
        f"/api/v1/projects/{project_id}/continuity/issues/{pingpong_issue['id']}/resolve",
        json={"apply_suggested_action": True},
        headers=headers,
    )
    assert reassign_resp.status_code == 200, reassign_resp.text
    assert reassign_resp.json()["data"]["action_applied"] == "reassign_segment_speaker"

    # 7. Verify Continuity Fact Ledger endpoint
    facts_resp = client.get(f"/api/v1/projects/{project_id}/continuity/facts", headers=headers)
    assert facts_resp.status_code == 200
    assert facts_resp.json()["data"]["total"] == 2

    # 8. Verify project setting `extract_continuity_facts_on_tag` persists
    settings_resp = client.patch(
        f"/api/v1/projects/{project_id}/settings",
        json={"extract_continuity_facts_on_tag": True},
        headers=headers,
    )
    assert settings_resp.status_code == 200
    assert settings_resp.json()["data"]["settings"]["extract_continuity_facts_on_tag"] is True


def test_tier2_hybrid_llm_adjudication_mocked(client):
    seeded = asyncio.run(_seed_continuity_project())
    project_id = seeded["project_id"]
    headers = _auth_headers(client)

    async def _fake_complete_json(*, system_prompt, user_payload, response_model, **kwargs):
        issues = user_payload.get("issues", [])
        decisions = []
        for idx, item in enumerate(issues):
            if idx == 0:
                decisions.append(
                    LLMAdjudicationDecisionSchema(
                        issue_id=item["issue_id"],
                        verdict="plot_event",
                        confidence=0.92,
                        rationale="Intentional flashback / disguise scene.",
                    )
                )
            else:
                decisions.append(
                    LLMAdjudicationDecisionSchema(
                        issue_id=item["issue_id"],
                        verdict="confirmed",
                        confidence=0.96,
                        rationale="Clear continuity discrepancy verified from excerpts.",
                    )
                )
        return (
            LLMAdjudicationBatchSchema(decisions=decisions),
            {
                "prompt_tokens": 1200,
                "completion_tokens": 250,
                "total_tokens": 1450,
                "cached_tokens": 400,
            },
        )

    async def _run_hybrid():
        factory = get_session_factory()
        async with factory() as db:
            with (
                patch.object(settings, "DEEPSEEK_API_KEY", "test-key"),
                patch(
                    "app.services.continuity_engine.StructuredLLMClient.complete_json",
                    new=AsyncMock(side_effect=_fake_complete_json),
                ),
            ):
                return await ContinuityJobService.execute_run_inline(
                    project_id=project_id,
                    user_id=seeded["user_id"],
                    payload=ContinuityAuditStartSchema(mode="hybrid", max_llm_adjudications=10),
                    db=db,
                )

    run = asyncio.run(_run_hybrid())
    assert run.status == "completed"
    assert run.llm_usage_json is not None
    assert run.llm_usage_json["total_tokens"] > 0
    assert run.llm_usage_json["adjudicated_count"] >= 2
    assert run.llm_usage_json["estimated_cost_usd"] > 0

    issues_resp = client.get(f"/api/v1/projects/{project_id}/continuity/issues", headers=headers)
    items = issues_resp.json()["data"]["items"]
    verdicts = {i["llm_verdict"] for i in items}
    assert "confirmed" in verdicts
    assert "plot_event" in verdicts
    # High-confidence plot_event should be downgraded to info
    plot_items = [i for i in items if i["llm_verdict"] == "plot_event"]
    assert all(i["severity"] == "info" for i in plot_items)
