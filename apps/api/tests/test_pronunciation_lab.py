import asyncio
import base64
import uuid

from app.core.config import settings
from app.db.session import get_session_factory
from app.models.chapter import ChapterModel, ScriptSegmentModel
from app.models.character import CharacterModel
from app.models.project import ProjectModel
from app.models.user import UserModel
from fastapi.testclient import TestClient
from sqlalchemy import select


def _auth_headers(client: TestClient) -> dict[str, str]:
    resp = client.post(
        "/api/v1/auth/login",
        json={"email": settings.FIRST_USER_EMAIL, "password": settings.FIRST_USER_PASSWORD},
    )
    assert resp.status_code == 200, resp.text
    token = resp.json()["data"]["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _seed_fantasy_novel() -> str:
    """Create a multi-chapter fantasy novel directly in the isolated test DB."""
    project_id = str(uuid.uuid4())

    async def _seed():
        factory = get_session_factory()
        async with factory() as db:
            user = (
                await db.execute(
                    select(UserModel).where(UserModel.email == settings.FIRST_USER_EMAIL)
                )
            ).scalar_one()
            project = ProjectModel(
                id=project_id,
                user_id=user.id,
                title="Chronicles of Deculein",
                author="Test Author",
                genre="Fantasy",
            )
            db.add(project)
            await db.flush()

            db.add(
                CharacterModel(
                    id=str(uuid.uuid4()),
                    project_id=project_id,
                    name="Deculein",
                    slug="deculein",
                    aliases=["Baek Yu-Seol"],
                    dialogue_count=12,
                    is_system=False,
                    is_general=False,
                )
            )

            ch1 = ChapterModel(
                id=str(uuid.uuid4()),
                project_id=project_id,
                chapter_number=1,
                order_index=0,
                title="The Altar of Orichalcum",
            )
            ch2 = ChapterModel(
                id=str(uuid.uuid4()),
                project_id=project_id,
                chapter_number=2,
                order_index=1,
                title="The Fall of K'thara",
            )
            db.add_all([ch1, ch2])
            await db.flush()

            segments = [
                ScriptSegmentModel(
                    id=str(uuid.uuid4()),
                    chapter_id=ch1.id,
                    order_index=0,
                    text="Deculein raised the Orichalcum blade before the silent assembly.",
                ),
                ScriptSegmentModel(
                    id=str(uuid.uuid4()),
                    chapter_id=ch1.id,
                    order_index=1,
                    text="Baek Yu-Seol whispered a forbidden spell against the Kraken.",
                ),
                ScriptSegmentModel(
                    id=str(uuid.uuid4()),
                    chapter_id=ch2.id,
                    order_index=0,
                    text="In the citadel of K'thara, Deculein stood alone at midnight.",
                ),
            ]
            db.add_all(segments)
            await db.commit()

    asyncio.run(_seed())
    return project_id


def test_g2p_inspect_flags_oov_and_heteronyms(client: TestClient):
    headers = _auth_headers(client)
    resp = client.post(
        "/api/v1/pronunciation-lab/g2p",
        json={
            "text": "Deculein will read the Orichalcum scroll in K'thara.",
            "target_engine": "kokoro-82m",
        },
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["flagged_count"] >= 3
    by_norm = {t["normalized"]: t for t in data["tokens"]}
    assert by_norm["deculein"]["is_oov"] is True
    assert by_norm["read"]["is_heteronym"] is True
    assert by_norm["orichalcum"]["known_fix"] == "oricalcum"


def test_audition_returns_before_and_after_wav(client: TestClient):
    headers = _auth_headers(client)
    resp = client.post(
        "/api/v1/pronunciation-lab/audition",
        json={
            "sentence": "Deculein raised Mjolnir.",
            "phrase": "Mjolnir",
            "replacement": "Me-yol-neer",
            "override_type": "respelling",
            "engine_ids": ["qwen3-tts", "kokoro-82m"],
        },
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    clips = resp.json()["data"]["clips"]
    assert len(clips) == 2
    assert "Me-yol-neer" in clips[0]["compiled_after"]
    assert base64.b64decode(clips[0]["before_audio_base64"]).startswith(b"RIFF")
    assert base64.b64decode(clips[0]["after_audio_base64"]).startswith(b"RIFF")


def test_reusable_glossary_crud_pls_export_and_project_attach(client: TestClient):
    headers = _auth_headers(client)
    project_id = _seed_fantasy_novel()

    # Create glossary with starter pack
    create_resp = client.post(
        "/api/v1/pronunciation-lab/glossaries",
        json={
            "name": "Norse & LitRPG Bible",
            "genre_tag": "Fantasy",
            "seed_starter_pack": True,
        },
        headers=headers,
    )
    assert create_resp.status_code == 200, create_resp.text
    glossary = create_resp.json()["data"]
    assert glossary["entries_count"] >= 40
    glossary_id = glossary["id"]

    # Add custom entry
    add_resp = client.post(
        f"/api/v1/pronunciation-lab/glossaries/{glossary_id}/entries",
        json={
            "phrase": "Deculein",
            "override_type": "respelling",
            "replacement": "Deh-kyoo-lane",
            "ipa_value": "/dɛˈkjuːleɪn/",
            "match_case": True,
        },
        headers=headers,
    )
    assert add_resp.status_code == 200, add_resp.text

    # Export W3C .pls XML
    pls_resp = client.get(
        f"/api/v1/pronunciation-lab/glossaries/{glossary_id}/export/pls",
        headers=headers,
    )
    assert pls_resp.status_code == 200
    assert "<lexicon" in pls_resp.text
    assert "<grapheme>Deculein</grapheme>" in pls_resp.text
    assert "<alias>Deh-kyoo-lane</alias>" in pls_resp.text

    # Attach & sync to project
    attach_resp = client.post(
        f"/api/v1/pronunciation-lab/glossaries/{glossary_id}/attach",
        json={"project_id": project_id, "sync_to_project_rules": True},
        headers=headers,
    )
    assert attach_resp.status_code == 200, attach_resp.text
    assert attach_resp.json()["data"]["synced_rules_count"] >= 41


def test_full_novel_audit_scan_review_and_apply(client: TestClient):
    headers = _auth_headers(client)
    project_id = _seed_fantasy_novel()

    # 1. Start full-novel audit inline (deterministic offline mode)
    start_resp = client.post(
        "/api/v1/pronunciation-lab/audits?run_inline=true",
        json={
            "project_id": project_id,
            "max_candidates": 50,
            "use_llm": False,
            "include_starter_matches": True,
        },
        headers=headers,
    )
    assert start_resp.status_code == 200, start_resp.text
    audit = start_resp.json()["data"]
    assert audit["status"] == "ready"
    assert audit["total_chapters"] == 2
    assert audit["total_segments"] == 3
    phrases_lower = {i["phrase"].lower(): i for i in audit["items"]}
    assert "deculein" in phrases_lower
    assert "orichalcum" in phrases_lower
    assert phrases_lower["deculein"]["occurrences_count"] == 2

    audit_id = audit["id"]

    # 2. Bulk approve high-confidence fixes (e.g. Orichalcum / Kraken)
    bulk_resp = client.post(
        f"/api/v1/pronunciation-lab/audits/{audit_id}/bulk-approve",
        json={"confidence": "high"},
        headers=headers,
    )
    assert bulk_resp.status_code == 200, bulk_resp.text
    assert bulk_resp.json()["data"]["approved_count"] >= 1

    # 3. Individually approve Deculein with a custom phonetic override
    deculein_item = phrases_lower["deculein"]
    decide_resp = client.patch(
        f"/api/v1/pronunciation-lab/audits/{audit_id}/items/{deculein_item['item_id']}",
        json={"status": "approved", "replacement": "Deh-kyoo-lane"},
        headers=headers,
    )
    assert decide_resp.status_code == 200, decide_resp.text

    # 4. Apply approved rules to project + save into a brand-new reusable glossary
    apply_resp = client.post(
        f"/api/v1/pronunciation-lab/audits/{audit_id}/apply",
        json={
            "apply_to_project": True,
            "create_glossary_name": "Deculein Series Bible",
        },
        headers=headers,
    )
    assert apply_resp.status_code == 200, apply_resp.text
    applied = apply_resp.json()["data"]
    assert applied["rules_created"] >= 2
    assert applied["glossary_name"] == "Deculein Series Bible"
    assert applied["glossary_entries_saved"] >= 2

    # 5. Confirm rules now live on the project
    rules_resp = client.get(f"/api/v1/projects/{project_id}/pronunciation", headers=headers)
    assert rules_resp.status_code == 200
    rule_map = {r["phrase"].lower(): r["replacement"] for r in rules_resp.json()["data"]["rules"]}
    assert rule_map["deculein"] == "Deh-kyoo-lane"
