"""Phase 1 Production Reliability tests:
- Two-layer staleness signatures (speech vs. mix/master isolation)
- Legacy 'unverified' labelling (never silently treated as current)
- Missing & Stale generation scope
- Safe preservation of previously approved takes across cancel/retake
- Unified Chapter Production Status & verify-takes endpoint
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from app.core.production_signatures import (
    build_chapter_production_status,
    compute_chapter_mix_signature,
    compute_speech_source_signature,
    diff_mix_signature_snapshots,
    diff_speech_signature_snapshots,
    resolve_segment_freshness,
)


def test_speech_signature_ignores_mix_only_changes() -> None:
    """Changing atmosphere, pauses, or non-replace Foley must NOT invalidate speech takes."""
    sig1, snap1 = compute_speech_source_signature(
        text="Hold the line, Captain!",
        sfx_cues=[{"action": "after", "name": "sword_clash", "volume": 0.8}],
        voice_id="voice-1",
        voice_audio_sha256="abc123",
        tts_model="qwen3-tts",
        emotion="urgent",
        delivery_type="dialogue",
        speed=1.0,
    )
    # Trivial whitespace and different 'after' Foley cue -> identical speech signature
    sig2, snap2 = compute_speech_source_signature(
        text="  Hold  the line,   Captain!  ",
        sfx_cues=[{"action": "after", "name": "thunder_boom", "volume": 1.0}],
        voice_id="voice-1",
        voice_audio_sha256="abc123",
        tts_model="qwen3-tts",
        emotion="urgent",
        delivery_type="dialogue",
        speed=1.0,
    )
    assert sig1 == sig2
    assert snap1 == snap2


def test_speech_signature_detects_text_voice_and_model_changes() -> None:
    sig_orig, snap_orig = compute_speech_source_signature(
        text="The gate is open.",
        voice_id="voice-a",
        voice_audio_sha256="ref-v1",
        tts_model="qwen3-tts",
        emotion="calm",
        delivery_type="narration",
    )

    sig_text, snap_text = compute_speech_source_signature(
        text="The gate is closed.",
        voice_id="voice-a",
        voice_audio_sha256="ref-v1",
        tts_model="qwen3-tts",
        emotion="calm",
        delivery_type="narration",
    )
    assert sig_text != sig_orig
    assert "Spoken text changed" in diff_speech_signature_snapshots(snap_orig, snap_text)

    sig_voice, snap_voice = compute_speech_source_signature(
        text="The gate is open.",
        voice_id="voice-b",
        voice_audio_sha256="ref-v1",
        tts_model="qwen3-tts",
        emotion="calm",
        delivery_type="narration",
    )
    assert sig_voice != sig_orig
    assert "Character voice changed" in diff_speech_signature_snapshots(snap_orig, snap_voice)

    sig_ref, snap_ref = compute_speech_source_signature(
        text="The gate is open.",
        voice_id="voice-a",
        voice_audio_sha256="ref-v2",
        tts_model="qwen3-tts",
        emotion="calm",
        delivery_type="narration",
    )
    assert sig_ref != sig_orig
    assert "Voice reference audio updated" in diff_speech_signature_snapshots(snap_orig, snap_ref)

    sig_model, snap_model = compute_speech_source_signature(
        text="The gate is open.",
        voice_id="voice-a",
        voice_audio_sha256="ref-v1",
        tts_model="indextts-2.5",
        emotion="calm",
        delivery_type="narration",
    )
    assert sig_model != sig_orig
    assert "TTS model or version changed" in diff_speech_signature_snapshots(snap_orig, snap_model)


def test_legacy_take_without_signature_is_unverified_not_current() -> None:
    live_sig, live_snap = compute_speech_source_signature(text="Hello world.")
    freshness, reasons = resolve_segment_freshness(
        has_audio=True,
        take_signature=None,
        take_snapshot=None,
        live_signature=live_sig,
        live_snapshot=live_snap,
    )
    assert freshness == "unverified"
    assert reasons == ["Legacy take without source signature"]


def test_mix_signature_invalidates_only_final_master_on_atmosphere_or_pause_change() -> None:
    seg1 = SimpleNamespace(
        id="s1",
        order_index=0,
        active_take_id="t1",
        audio_url="https://r2/s1.wav",
        duration_ms=2500,
        pause_after_ms=440,
        sfx_cues=[],
        atmosphere_id="rain-1",
        atmosphere_volume=0.2,
        voice_filter_id=None,
    )
    mix_sig_1, mix_snap_1 = compute_chapter_mix_signature(segments=[seg1], pacing_cfg=None)

    # Change background atmosphere volume & pause — speech take is untouched!
    seg1_edited = SimpleNamespace(
        **{**seg1.__dict__, "atmosphere_volume": 0.45, "pause_after_ms": 200}
    )
    mix_sig_2, mix_snap_2 = compute_chapter_mix_signature(segments=[seg1_edited], pacing_cfg=None)

    assert mix_sig_1 != mix_sig_2
    reasons = diff_mix_signature_snapshots(mix_snap_1, mix_snap_2)
    assert "Background atmosphere changed" in reasons
    assert "Segment timing or pauses changed" in reasons

    status = build_chapter_production_status(
        chapter_audio_url="https://r2/ch1.wav",
        chapter_audio_job_status="complete",
        stored_mix_signature=mix_sig_1,
        stored_mix_snapshot=mix_snap_1,
        live_mix_signature=mix_sig_2,
        live_mix_snapshot=mix_snap_2,
        freshness_counts={"current": 1, "stale": 0, "unverified": 0, "missing": 0},
    )
    assert status["speech"]["state"] == "complete"
    assert status["foley_and_mixing"]["state"] == "out_of_date"
    assert status["final_master"]["state"] == "needs_rebuild"
    assert status["overall_state"] == "needs_rebuild"
    assert status["recommended_action"] == "rebuild_master"


@pytest.mark.asyncio
async def test_chapter_detail_verify_takes_and_missing_stale_scope(client) -> None:
    """End-to-end API test for legacy Unverified -> Verify -> Mix vs Speech Stale -> Scoped Generate -> Safe Cancel."""
    from app.core.security import create_access_token, encrypt_secret
    from app.db.session import get_session_factory
    from app.models.chapter import ChapterModel, ScriptSegmentModel
    from app.models.kaggle_account import KaggleAccountModel
    from app.models.project import ProjectModel
    from app.models.segment_take import SegmentTakeModel
    from app.models.user import UserModel
    from sqlalchemy import select

    factory = get_session_factory()
    async with factory() as db_session:
        user = (await db_session.execute(select(UserModel))).scalars().first()
        assert user is not None

        # Ensure a dummy Kaggle account exists for dev-offline scoped generation test
        acc = (
            (
                await db_session.execute(
                    select(KaggleAccountModel).where(KaggleAccountModel.user_id == user.id)
                )
            )
            .scalars()
            .first()
        )
        if not acc:
            acc = KaggleAccountModel(
                user_id=user.id,
                username="phase1_test_worker",
                encrypted_key=encrypt_secret("KGAT_testdummy_phase1"),
                is_active=True,
                status="available",
            )
            db_session.add(acc)

        project = ProjectModel(
            user_id=user.id,
            title="Reliability Test Novel",
            status="parsed",
        )
        db_session.add(project)
        await db_session.flush()

        chapter = ChapterModel(
            project_id=project.id,
            chapter_number=1,
            title="Chapter 1",
            order_index=0,
            status="complete",
            audio_url="https://example.com/ch1.wav",
            audio_job_status="complete",
        )
        db_session.add(chapter)
        await db_session.flush()

        from app.models.character import CharacterModel

        character = CharacterModel(
            project_id=project.id,
            name="Captain Vance",
            slug="captain-vance",
            gender="male",
            assigned_voice_id="voice-vance-1",
            assigned_voice_name="Vance Voice",
        )
        db_session.add(character)
        await db_session.flush()

        seg_legacy = ScriptSegmentModel(
            chapter_id=chapter.id,
            order_index=0,
            text="First legacy line.",
            speaker="Captain Vance",
            character_id=character.id,
            delivery_type="dialogue",
            is_dialogue=True,
            audio_status="complete",
            audio_url="https://example.com/seg1.wav",
            duration_ms=1800,
        )
        seg_missing = ScriptSegmentModel(
            chapter_id=chapter.id,
            order_index=1,
            text="Second missing line.",
            speaker="Narrator",
            delivery_type="narration",
            audio_status="pending",
        )
        db_session.add_all([seg_legacy, seg_missing])
        await db_session.flush()

        # Legacy take with NO source_signature_sha256
        legacy_take = SegmentTakeModel(
            segment_id=seg_legacy.id,
            chapter_id=chapter.id,
            project_id=project.id,
            take_number=1,
            is_active=True,
            tts_model="qwen3-tts",
            audio_url="https://example.com/seg1.wav",
            duration_ms=1800,
        )
        db_session.add(legacy_take)
        await db_session.flush()
        seg_legacy.active_take_id = legacy_take.id
        await db_session.commit()

        project_id = project.id
        chapter_id = chapter.id
        seg_legacy_id = seg_legacy.id
        seg_missing_id = seg_missing.id
        legacy_take_id = legacy_take.id
        token = create_access_token(user.id)

    headers = {"Authorization": f"Bearer {token}"}

    # 1. GET chapter detail -> seg_legacy MUST be 'unverified', seg_missing 'missing'
    resp = client.get(f"/api/v1/projects/{project_id}/chapters/{chapter_id}", headers=headers)
    assert resp.status_code == 200
    data = resp.json()["data"]
    segs = data["segments"]
    assert segs[0]["take_freshness"] == "unverified"
    assert segs[1]["take_freshness"] == "missing"
    prod = data["production_status"]
    assert prod["speech"]["unverified_count"] == 1
    assert prod["speech"]["missing_count"] == 1
    assert prod["final_master"]["state"] == "unverified"

    # 2. POST verify-takes -> legacy take becomes 'current', master becomes 'current'
    verify_resp = client.post(
        f"/api/v1/projects/{project_id}/chapters/{chapter_id}/verify-takes",
        json={"verify_master": True},
        headers=headers,
    )
    assert verify_resp.status_code == 200
    verify_data = verify_resp.json()["data"]
    assert verify_data["verified_segments_count"] == 1
    assert verify_data["verified_master"] is True
    assert verify_data["production_status"]["speech"]["current_count"] == 1
    assert verify_data["production_status"]["final_master"]["state"] == "current"

    # 3. Edit ONLY atmosphere on seg_legacy -> speech stays 'current', final master becomes 'needs_rebuild'
    atmo_resp = client.patch(
        f"/api/v1/projects/{project_id}/segments/{seg_legacy_id}",
        json={"atmosphere_id": "forest-wind", "atmosphere_volume": 0.35},
        headers=headers,
    )
    assert atmo_resp.status_code == 200
    detail_after_atmo = client.get(
        f"/api/v1/projects/{project_id}/chapters/{chapter_id}", headers=headers
    ).json()["data"]
    assert detail_after_atmo["segments"][0]["take_freshness"] == "current"
    assert detail_after_atmo["production_status"]["foley_and_mixing"]["state"] == "out_of_date"
    assert detail_after_atmo["production_status"]["final_master"]["state"] == "needs_rebuild"
    assert (
        "Background atmosphere changed"
        in detail_after_atmo["production_status"]["final_master"]["reasons"]
    )

    # 4. Generate with scope='missing_and_stale' -> ONLY seg_missing is queued, seg_legacy stays 'complete'
    gen_resp = client.post(
        f"/api/v1/projects/{project_id}/chapters/{chapter_id}/generate-audio",
        json={"scope": "missing_and_stale", "allow_dev_offline": True},
        headers=headers,
    )
    assert gen_resp.status_code == 200
    async with factory() as db_session:
        s0 = await db_session.get(ScriptSegmentModel, seg_legacy_id)
        s1 = await db_session.get(ScriptSegmentModel, seg_missing_id)
        assert s0 is not None and s1 is not None
        assert s0.audio_status == "complete"
        assert s0.active_take_id == legacy_take_id
        assert s1.audio_status == "queued"

    # 5. Cancel batch audio -> seg_legacy remains 'complete' with its approved take preserved
    cancel_resp = client.post(f"/api/v1/projects/{project_id}/cancel-batch-audio", headers=headers)
    assert cancel_resp.status_code == 200
    async with factory() as db_session:
        s0 = await db_session.get(ScriptSegmentModel, seg_legacy_id)
        s1 = await db_session.get(ScriptSegmentModel, seg_missing_id)
        assert s0 is not None and s1 is not None
        assert s0.audio_status == "complete"
        assert s0.active_take_id == legacy_take_id
        assert s1.audio_status == "pending"

    # 6. Edit spoken text on seg_legacy -> speech becomes 'stale' with exact reason, approved take still preserved!
    text_resp = client.patch(
        f"/api/v1/projects/{project_id}/segments/{seg_legacy_id}",
        json={"text": "First edited line."},
        headers=headers,
    )
    assert text_resp.status_code == 200
    detail_after_text = client.get(
        f"/api/v1/projects/{project_id}/chapters/{chapter_id}", headers=headers
    ).json()["data"]
    assert detail_after_text["segments"][0]["take_freshness"] == "stale"
    assert "Spoken text changed" in detail_after_text["segments"][0]["stale_reasons"]
    assert detail_after_text["segments"][0]["active_take_id"] == legacy_take_id
    assert detail_after_text["segments"][0]["audio_url"] is not None

    # 7. Explicit Google Colab single-chapter dispatch works with scope='missing_and_stale'
    from app.models.colab_account import ColabAccountModel

    async with factory() as db_session:
        colab_acc = ColabAccountModel(
            user_id=user.id,
            label="Colab Pro Account 1",
            encrypted_credentials=encrypt_secret('{"refresh_token":"dummy"}'),
            default_gpu="T4",
            is_active=True,
            status="available",
        )
        db_session.add(colab_acc)
        await db_session.commit()
        colab_acc_id = colab_acc.id

    colab_gen_resp = client.post(
        f"/api/v1/projects/{project_id}/chapters/{chapter_id}/generate-audio",
        json={
            "colab_account_id": colab_acc_id,
            "scope": "missing_and_stale",
            "allow_dev_offline": True,
        },
        headers=headers,
    )
    assert colab_gen_resp.status_code == 200
    colab_gen_data = colab_gen_resp.json()["data"]
    assert colab_gen_data["kaggle_account_used"] == "Colab Pro Account 1"
    assert "Google Colab worker" in colab_gen_data["message"]
