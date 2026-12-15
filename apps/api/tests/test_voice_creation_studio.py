"""Voice Creation Studio tests: 8-model adapter registry, honest Guidance Scale mapping,
DB-persistent jobs across reload, unequivocal auto-drafting, and zero-duplicate promotion."""

from __future__ import annotations

import ast

import pytest
from app.db.session import get_session_factory, init_db
from app.models.user import UserModel
from app.models.voice import VoiceModel
from app.models.voice_creation_job import VoiceCreationJobModel
from app.services.voice import VoiceService
from app.services.voice_creation import (
    StandaloneVoiceCreationService,
    build_standalone_voice_design_colab_script,
    map_guidance_scale_to_qwen3_params,
)
from app.services.voice_design_models import (
    get_voice_design_adapter,
    list_voice_design_models,
)
from app.services.voice_design_models.omnivoice import (
    VALID_OMNIVOICE_ENGLISH_ITEMS,
    map_prompt_to_omnivoice_instruct,
)
from app.services.voice_design_models.spark_tts import extract_spark_attributes_from_prompt
from novelova_core.exceptions import ValidationError
from sqlalchemy import delete, select


def test_guidance_scale_maps_honestly_to_qwen3_sampling_params():
    low = map_guidance_scale_to_qwen3_params(0.0)
    mid = map_guidance_scale_to_qwen3_params(0.5)
    high = map_guidance_scale_to_qwen3_params(1.0)

    assert low["temperature"] > mid["temperature"] > high["temperature"]
    assert low["top_p"] > mid["top_p"] > high["top_p"]
    assert low["top_k"] > mid["top_k"] > high["top_k"]
    assert low["repetition_penalty"] < mid["repetition_penalty"] < high["repetition_penalty"]


def test_all_8_voice_design_models_registry_and_valid_colab_scripts():
    models = list_voice_design_models()
    ids = [m["id"] for m in models]
    assert ids == [
        "qwen3-voicedesign",
        "voxcpm2",
        "omnivoice",
        "maya1",
        "parler-tts-large",
        "moss-voicegenerator",
        "spark-tts-0.5b",
        "voicesculptor-vd",
    ]

    for model_id in ids:
        adapter = get_voice_design_adapter(model_id)
        low = adapter.map_guidance(0.0)
        mid = adapter.map_guidance(0.5)
        high = adapter.map_guidance(1.0)
        assert low["guidance_scale"] == 0.0
        assert mid["guidance_scale"] == 0.5
        assert high["guidance_scale"] == 1.0

        src = build_standalone_voice_design_colab_script(
            job_id=f"vdstudio_{model_id[:6]}",
            prompt="Warm older woman with a calm, resonant cadence",
            preview_text="The lantern glowed softly against the rain.",
            sampling_params=mid,
            seeds=[101, 202, 303],
            r2_endpoint="http://localhost:9000",
            r2_bucket="novelova",
            r2_access_key="ak",
            r2_secret_key="sk",
            model_id=model_id,
        )
        # Every generated Colab worker script must be syntactically valid Python
        ast.parse(src)
        assert adapter.info.hf_repo in src

    # OmniVoice strict whitelist mapping for natural-language prompts
    omni_instruct = map_prompt_to_omnivoice_instruct(
        "A warm, resonant adult male narrator with a calm pace, velvety low register, and gentle storytelling cadence."
    )
    omni_items = [item.strip() for item in omni_instruct.split(",")]
    assert len(omni_items) >= 2
    assert all(item in VALID_OMNIVOICE_ENGLISH_ITEMS for item in omni_items)
    assert "male" in omni_items
    assert "low pitch" in omni_items

    # Exact OmniVoice instruct passthrough
    assert (
        map_prompt_to_omnivoice_instruct("female, british accent, whisper")
        == "female, british accent, whisper"
    )

    # Spark-TTS structured CoT attribute extraction
    attrs = extract_spark_attributes_from_prompt(
        "A very deep booming male commander speaking slowly and deliberately"
    )
    assert attrs == {"gender": "male", "pitch": "very_low", "speed": "low"}

    with pytest.raises(ValidationError):
        get_voice_design_adapter("nonexistent-model")


@pytest.mark.asyncio
async def test_db_persistence_auto_drafting_and_zero_duplicate_bank_promotion():
    await init_db()
    created_voice_ids: list[str] = []
    created_job_ids: list[str] = []

    async with get_session_factory()() as db:
        user = (await db.execute(select(UserModel).limit(1))).scalar_one()

        try:
            job = await StandaloneVoiceCreationService.start_job(
                user=user,
                prompt="Deep gravelly fantasy commander with calm authority",
                preview_text=None,
                generate_preview_text=True,
                guidance_scale=0.7,
                colab_account_id=None,
                allow_dev_offline=True,
                db=db,
                model_id="voxcpm2",
            )
            created_job_ids.append(job["job_id"])

            assert job["status"] == "complete"
            assert job["model_id"] == "voxcpm2"
            assert job["hf_repo"] == "openbmb/VoxCPM2"
            assert job["auto_drafted"] is True
            assert len(job["variations"]) == 3
            assert all(v.get("draft_voice_id") for v in job["variations"])

            auto_draft_ids = [v["draft_voice_id"] for v in job["variations"]]
            created_voice_ids.extend(auto_draft_ids)

            # Job must persist in DB and be retrievable via list_jobs (survives page refresh!)
            recent = await StandaloneVoiceCreationService.list_jobs(user.id, db, limit=10)
            assert any(j["job_id"] == job["job_id"] for j in recent)

            # All 3 variations are ALREADY in Voice Studio Drafts without the user clicking Save,
            # and NONE of them pollute the Voice Bank yet!
            bank_voices = await VoiceService.list_voices(user.id, None, db, status="bank")
            bank_ids = {v.id for v in bank_voices}
            assert not any(vid in bank_ids for vid in auto_draft_ids)

            draft_voices = await VoiceService.list_voices(user.id, None, db, status="draft")
            draft_ids = {v.id for v in draft_voices}
            assert all(vid in draft_ids for vid in auto_draft_ids)

            # Verify WAV bytes for variation 0
            wav = await StandaloneVoiceCreationService.get_variation_audio_bytes(
                job["job_id"], 0, user.id, db
            )
            assert wav[:4] == b"RIFF"

            # Promote variation 1 to Voice Bank -> updates EXISTING draft row in place (zero duplicates!)
            promoted = await StandaloneVoiceCreationService.save_selected_variations(
                job_id=job["job_id"],
                user=user,
                variation_indices=[1],
                name="Commander Final",
                gender="male",
                destination="bank",
                is_global=True,
                db=db,
            )
            assert len(promoted) == 1
            assert promoted[0].id == auto_draft_ids[1]
            assert promoted[0].status == "bank"
            assert promoted[0].name == "Commander Final"
            assert promoted[0].design_settings_json["model_id"] == "voxcpm2"

            # Variations 0 and 2 must STILL be safely preserved in Voice Studio Drafts!
            draft_voices_after = await VoiceService.list_voices(user.id, None, db, status="draft")
            draft_ids_after = {v.id for v in draft_voices_after}
            assert auto_draft_ids[0] in draft_ids_after
            assert auto_draft_ids[2] in draft_ids_after
            assert auto_draft_ids[1] not in draft_ids_after
        finally:
            if created_voice_ids:
                await db.execute(delete(VoiceModel).where(VoiceModel.id.in_(created_voice_ids)))
            if created_job_ids:
                await db.execute(
                    delete(VoiceCreationJobModel).where(
                        VoiceCreationJobModel.id.in_(created_job_ids)
                    )
                )
            await db.commit()
