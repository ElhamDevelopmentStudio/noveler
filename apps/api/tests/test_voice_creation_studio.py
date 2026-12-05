"""Voice Creation Studio tests: honest Guidance Scale mapping, 3-variation generation,
multi-select saving (1, 2, or all 3), and Voice Studio Draft vs. Voice Bank isolation."""

from __future__ import annotations

import ast

import pytest
from app.db.session import get_session_factory, init_db
from app.models.user import UserModel
from app.models.voice import VoiceModel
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


def test_standalone_colab_worker_script_is_valid_python():
    src = build_standalone_voice_design_colab_script(
        job_id="vdstudio_test123",
        prompt="Warm older narrator with calm cadence",
        preview_text="Hello world.",
        sampling_params=map_guidance_scale_to_qwen3_params(0.6),
        seeds=[111, 222, 333],
        r2_endpoint="http://localhost:9000",
        r2_bucket="novelova",
        r2_access_key="ak",
        r2_secret_key="sk",
    )
    ast.parse(src)


@pytest.mark.asyncio
async def test_standalone_voice_design_3_variations_multi_save_and_draft_isolation():
    await init_db()
    created_ids: list[str] = []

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
            )
            assert job["status"] == "complete"
            assert len(job["variations"]) == 3
            assert job["preview_text"]

            # Verify WAV bytes for variation 0
            wav = await StandaloneVoiceCreationService.get_variation_audio_bytes(
                job["job_id"], 0, user.id
            )
            assert wav[:4] == b"RIFF"

            # Save 2 variations as Voice Studio Drafts
            drafts = await StandaloneVoiceCreationService.save_selected_variations(
                job_id=job["job_id"],
                user=user,
                variation_indices=[0, 2],
                name="Commander Test",
                gender="male",
                destination="draft",
                is_global=True,
                db=db,
            )
            assert len(drafts) == 2
            created_ids.extend(v.id for v in drafts)
            assert all(v.status == "draft" for v in drafts)
            assert all(v.source_type == "design" for v in drafts)
            assert drafts[0].name == "Commander Test #1"
            assert drafts[1].name == "Commander Test #3"

            # Drafts must NOT appear in default Voice Bank listing
            bank_voices = await VoiceService.list_voices(user.id, None, db, status="bank")
            bank_ids = {v.id for v in bank_voices}
            assert not any(vid in bank_ids for vid in created_ids)

            draft_voices = await VoiceService.list_voices(user.id, None, db, status="draft")
            draft_ids = {v.id for v in draft_voices}
            assert all(vid in draft_ids for vid in created_ids)

            # Save variation 1 directly to Voice Bank
            bank_saved = await StandaloneVoiceCreationService.save_selected_variations(
                job_id=job["job_id"],
                user=user,
                variation_indices=[1],
                name="Commander Final",
                gender="male",
                destination="bank",
                is_global=True,
                db=db,
            )
            assert len(bank_saved) == 1
            created_ids.append(bank_saved[0].id)
            assert bank_saved[0].status == "bank"
            assert bank_saved[0].name == "Commander Final"
        finally:
            if created_ids:
                await db.execute(delete(VoiceModel).where(VoiceModel.id.in_(created_ids)))
                await db.commit()


def test_phase_a_voice_design_model_registry_and_colab_scripts():
    models = list_voice_design_models()
    ids = [m["id"] for m in models]
    assert ids == ["qwen3-voicedesign", "voxcpm2", "omnivoice"]

    # VoxCPM2: true CFG mapping + valid Python Colab script
    vox = get_voice_design_adapter("voxcpm2")
    vox_low = vox.map_guidance(0.0)
    vox_mid = vox.map_guidance(0.5)
    vox_high = vox.map_guidance(1.0)
    assert vox_low["cfg_value"] < vox_mid["cfg_value"] < vox_high["cfg_value"]
    assert vox_low["inference_timesteps"] <= vox_mid["inference_timesteps"] <= vox_high["inference_timesteps"]
    vox_src = build_standalone_voice_design_colab_script(
        job_id="vdstudio_vox1",
        prompt="Warm young woman narrator",
        preview_text="Testing VoxCPM2.",
        sampling_params=vox_mid,
        seeds=[1, 2, 3],
        r2_endpoint="http://localhost:9000",
        r2_bucket="novelova",
        r2_access_key="ak",
        r2_secret_key="sk",
        model_id="voxcpm2",
    )
    ast.parse(vox_src)
    assert "openbmb/VoxCPM2" in vox_src
    assert "voxcpm" in vox_src

    # OmniVoice: diffusion CFG mapping + valid Python Colab script
    omni = get_voice_design_adapter("omnivoice")
    omni_low = omni.map_guidance(0.0)
    omni_mid = omni.map_guidance(0.5)
    omni_high = omni.map_guidance(1.0)
    assert omni_low["cfg_value"] < omni_mid["cfg_value"] < omni_high["cfg_value"]
    assert omni_low["num_step"] < omni_mid["num_step"] < omni_high["num_step"]
    omni_src = build_standalone_voice_design_colab_script(
        job_id="vdstudio_omni1",
        prompt="British female, low pitch",
        preview_text="Testing OmniVoice [laughter].",
        sampling_params=omni_mid,
        seeds=[4, 5, 6],
        r2_endpoint="http://localhost:9000",
        r2_bucket="novelova",
        r2_access_key="ak",
        r2_secret_key="sk",
        model_id="omnivoice",
    )
    ast.parse(omni_src)
    assert "k2-fsa/OmniVoice" in omni_src
    assert "omnivoice" in omni_src

    # Unknown model raises ValidationError
    with pytest.raises(ValidationError):
        get_voice_design_adapter("nonexistent-model")


@pytest.mark.asyncio
async def test_standalone_voice_design_persists_selected_model_id():
    await init_db()
    created_ids: list[str] = []

    async with get_session_factory()() as db:
        user = (await db.execute(select(UserModel).limit(1))).scalar_one()
        try:
            job = await StandaloneVoiceCreationService.start_job(
                user=user,
                prompt="Crisp studio female narrator",
                preview_text="Forty-eight kilohertz clarity.",
                generate_preview_text=False,
                guidance_scale=0.5,
                colab_account_id=None,
                allow_dev_offline=True,
                db=db,
                model_id="voxcpm2",
            )
            assert job["model_id"] == "voxcpm2"
            assert job["hf_repo"] == "openbmb/VoxCPM2"
            assert job["sampling_params"]["cfg_value"] == 2.0

            saved = await StandaloneVoiceCreationService.save_selected_variations(
                job_id=job["job_id"],
                user=user,
                variation_indices=[0],
                name="VoxCPM Studio Test",
                gender="female",
                destination="draft",
                is_global=True,
                db=db,
            )
            created_ids.extend(v.id for v in saved)
            assert saved[0].design_settings_json["model_id"] == "voxcpm2"
            assert saved[0].design_settings_json["hf_repo"] == "openbmb/VoxCPM2"
        finally:
            if created_ids:
                await db.execute(delete(VoiceModel).where(VoiceModel.id.in_(created_ids)))
                await db.commit()
