"""Sound Effects Studio tests: 4 T4 SFX adapters, equal-power seamless loop DSP,
LLM prompt sharpener, DB persistence across reload, auto-drafting, and Favorites."""

from __future__ import annotations

import ast
import math

import pytest
from app.db.session import get_session_factory, init_db
from app.models.sfx import SFXModel
from app.models.sfx_creation_job import SfxCreationJobModel
from app.models.user import UserModel
from app.services.sfx import SFXService
from app.services.sfx_creation import (
    StandaloneSfxCreationService,
    infer_auto_sfx_duration,
    sharpen_sfx_prompt_with_llm,
)
from app.services.sfx_design_models import (
    apply_equal_power_loop_crossfade,
    get_sfx_design_adapter,
    list_sfx_design_models,
)
from novelova_core.exceptions import ValidationError
from sqlalchemy import delete, select


def test_all_4_sfx_adapters_and_valid_colab_scripts():
    models = list_sfx_design_models()
    ids = [m["id"] for m in models]
    assert ids == ["tangoflux", "audioldm2", "stable-audio-open", "moss-soundeffect"]

    for model_id in ids:
        adapter = get_sfx_design_adapter(model_id)
        low = adapter.map_prompt_influence(0.0)
        mid = adapter.map_prompt_influence(0.5)
        high = adapter.map_prompt_influence(1.0)
        assert low["prompt_influence"] == 0.0
        assert mid["prompt_influence"] == 0.5
        assert high["prompt_influence"] == 1.0

        src = adapter.build_colab_script(
            job_id=f"sfxstudio_{model_id[:6]}",
            prompt="Steady night rain on a corrugated tin roof, no speech, no music",
            duration_seconds=8.0,
            looping=True,
            sampling_params=mid,
            seeds=[11, 22, 33],
            r2_endpoint="http://localhost:9000",
            r2_bucket="novelova",
            r2_access_key="ak",
            r2_secret_key="sk",
        )
        ast.parse(src)
        assert adapter.info.hf_repo in src
        assert "apply_seamless_loop_np" in src

    with pytest.raises(ValidationError):
        get_sfx_design_adapter("nonexistent-sfx-model")


def test_equal_power_loop_crossfade_and_auto_duration():
    sr = 24000
    # 2 seconds of steady 220 Hz sine wave
    samples = [0.5 * math.sin(2.0 * math.pi * 220.0 * (i / sr)) for i in range(sr * 2)]
    looped = apply_equal_power_loop_crossfade(samples, sr, overlap_seconds=0.4)
    assert len(looped) == len(samples) - int(round(0.4 * sr))
    assert max(abs(x) for x in looped) > 0.4

    assert infer_auto_sfx_duration("heavy steel sword clash", looping=False) == 2.5
    assert infer_auto_sfx_duration("steady forest rain ambience", looping=False) == 10.0
    assert infer_auto_sfx_duration("crackling tavern fire", looping=True) == 12.0


@pytest.mark.asyncio
async def test_sfx_sharpen_prompt_db_persistence_auto_drafting_and_favorites():
    await init_db()
    created_sfx_ids: list[str] = []
    created_job_ids: list[str] = []

    sharpened = await sharpen_sfx_prompt_with_llm("rain on tin roof", looping=True)
    assert len(sharpened["sharpened_prompt"]) > 20
    assert sharpened["suggested_category"] == "atmosphere"

    async with get_session_factory()() as db:
        user = (await db.execute(select(UserModel).limit(1))).scalar_one()

        try:
            job = await StandaloneSfxCreationService.start_job(
                user=user,
                prompt=sharpened["sharpened_prompt"],
                original_prompt="rain on tin roof",
                model_id="tangoflux",
                duration_seconds=None,
                duration_auto=True,
                looping=True,
                prompt_influence=0.65,
                category="atmosphere",
                colab_account_id=None,
                allow_dev_offline=True,
                db=db,
            )
            created_job_ids.append(job["job_id"])

            assert job["status"] == "complete"
            assert job["looping"] is True
            assert job["auto_drafted"] is True
            assert len(job["variations"]) == 3
            auto_ids = [v["draft_sfx_id"] for v in job["variations"]]
            assert all(auto_ids)
            created_sfx_ids.extend(auto_ids)

            # Persisted in DB across reload
            recent = await StandaloneSfxCreationService.list_jobs(user.id, db, limit=10)
            assert any(j["job_id"] == job["job_id"] for j in recent)

            # Verify WAV bytes
            wav = await StandaloneSfxCreationService.get_variation_audio_bytes(
                job["job_id"], 0, user.id, db
            )
            assert wav[:4] == b"RIFF"

            # Toggle favorite on Take 1 -> appears in Favorites tab!
            fav = await SFXService.toggle_favorite(auto_ids[0], user.id, db)
            assert fav.is_favorite is True
            favorites = await SFXService.list_sfx(
                user.id, None, None, db, status=None, favorite_only=True
            )
            assert any(item.id == auto_ids[0] for item in favorites)

            # Promote Take 2 to Sound Bank -> updates existing draft in place (zero duplicates!)
            promoted = await StandaloneSfxCreationService.save_selected_variations(
                job_id=job["job_id"],
                user=user,
                variation_indices=[1],
                name="Tin Roof Night Rain",
                category="atmosphere",
                destination="bank",
                is_global=True,
                db=db,
            )
            assert len(promoted) == 1
            assert promoted[0].id == auto_ids[1]
            assert promoted[0].status == "bank"
            assert promoted[0].is_looping is True

            # Takes 1 & 3 remain safely in Drafts
            drafts = await SFXService.list_sfx(user.id, None, None, db, status="draft")
            draft_ids = {d.id for d in drafts}
            assert auto_ids[0] in draft_ids
            assert auto_ids[2] in draft_ids
            assert auto_ids[1] not in draft_ids
        finally:
            if created_sfx_ids:
                await db.execute(delete(SFXModel).where(SFXModel.id.in_(created_sfx_ids)))
            if created_job_ids:
                await db.execute(
                    delete(SfxCreationJobModel).where(SfxCreationJobModel.id.in_(created_job_ids))
                )
            await db.commit()
