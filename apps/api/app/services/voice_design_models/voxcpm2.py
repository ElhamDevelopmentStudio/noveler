"""OpenBMB VoxCPM2 (openbmb/VoxCPM2) 48 kHz Creative Voice Design adapter."""

from __future__ import annotations

from typing import Any

from app.services.voice_design_models.base import (
    VoiceDesignAdapter,
    VoiceDesignModelInfo,
    render_t4_colab_script,
)


class VoxCPM2VoiceDesignAdapter(VoiceDesignAdapter):
    info = VoiceDesignModelInfo(
        id="voxcpm2",
        name="VoxCPM2",
        hf_repo="openbmb/VoxCPM2",
        tagline="48 kHz studio · True CFG",
        sample_rate=48000,
        vram_gb="~8 GB",
        languages="30 languages",
        license="Apache 2.0",
        guidance_kind="cfg",
        guidance_label="Classifier-Free Guidance",
        inline_tags=[],
        is_default=False,
    )

    def map_guidance(self, guidance_scale: float) -> dict[str, Any]:
        """Map Guidance Scale [0.0..1.0] to VoxCPM2's real LocDiT CFG scale & steps.

        - 0.0 (Creative): cfg_value=1.20, inference_timesteps=10
        - 0.5 (Balanced): cfg_value=2.00, inference_timesteps=12
        - 1.0 (Strict):   cfg_value=3.00, inference_timesteps=15
        """
        g = max(0.0, min(1.0, float(guidance_scale)))
        if g <= 0.5:
            t = g / 0.5
            cfg_value = 1.20 + (2.00 - 1.20) * t
            steps = int(round(10 + (12 - 10) * t))
        else:
            t = (g - 0.5) / 0.5
            cfg_value = 2.00 + (3.00 - 2.00) * t
            steps = int(round(12 + (15 - 12) * t))

        return {
            "guidance_scale": round(g, 2),
            "cfg_value": round(cfg_value, 2),
            "inference_timesteps": steps,
        }

    def build_colab_script(
        self,
        *,
        job_id: str,
        prompt: str,
        preview_text: str,
        sampling_params: dict[str, Any],
        seeds: list[int],
        r2_endpoint: str | None,
        r2_bucket: str | None,
        r2_access_key: str | None,
        r2_secret_key: str | None,
    ) -> str:
        load_code = """
from voxcpm import VoxCPM
model = VoxCPM.from_pretrained(MODEL_ID, load_denoiser=False)
default_sr = int(getattr(getattr(model, "tts_model", None), "sample_rate", 48000))
"""
        gen_code = """
design_input = f"({CFG['prompt'].strip()}) {CFG['preview_text'].strip()}"
gen_kwargs = {
    "text": design_input,
    "cfg_value": float(sp["cfg_value"]),
    "inference_timesteps": int(sp["inference_timesteps"]),
}
sig = inspect.signature(model.generate)
if "normalize" in sig.parameters:
    gen_kwargs["normalize"] = True
with torch.inference_mode():
    audio_np = model.generate(**gen_kwargs)
sr = default_sr
"""
        return render_t4_colab_script(
            job_id=job_id,
            model_info=self.info,
            prompt=prompt,
            preview_text=preview_text,
            sampling_params=sampling_params,
            seeds=seeds,
            pip_packages=["voxcpm", "soundfile", "boto3"],
            load_model_code=load_code,
            generate_variation_code=gen_code,
            r2_endpoint=r2_endpoint,
            r2_bucket=r2_bucket,
            r2_access_key=r2_access_key,
            r2_secret_key=r2_secret_key,
        )
