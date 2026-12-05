"""AudioLDM 2 (cvssp/audioldm2) diffusers-native Text-to-SFX adapter."""

from __future__ import annotations

from typing import Any

from app.services.sfx_design_models.base import (
    SfxDesignAdapter,
    SfxModelInfo,
    render_t4_sfx_colab_script,
)


class AudioLDM2SfxAdapter(SfxDesignAdapter):
    info = SfxModelInfo(
        id="audioldm2",
        name="AudioLDM 2",
        hf_repo="cvssp/audioldm2",
        tagline="Lightweight ~6 GB · Punchy impacts",
        sample_rate=16000,
        max_duration_seconds=15.0,
        vram_gb="~6 GB",
        channels=1,
        license="CC-BY-NC-SA 4.0",
        guidance_label="Diffusion CFG",
        requires_hf_token=False,
        is_default=False,
    )

    def map_prompt_influence(self, prompt_influence: float) -> dict[str, Any]:
        p = max(0.0, min(1.0, float(prompt_influence)))
        if p <= 0.5:
            t = p / 0.5
            cfg = 2.0 + (3.5 - 2.0) * t
            steps = int(round(40 + (60 - 40) * t))
        else:
            t = (p - 0.5) / 0.5
            cfg = 3.5 + (6.0 - 3.5) * t
            steps = int(round(60 + (80 - 60) * t))
        return {
            "prompt_influence": round(p, 2),
            "guidance_scale": round(cfg, 2),
            "steps": steps,
        }

    def build_colab_script(
        self,
        *,
        job_id: str,
        prompt: str,
        duration_seconds: float,
        looping: bool,
        sampling_params: dict[str, Any],
        seeds: list[int],
        r2_endpoint: str | None,
        r2_bucket: str | None,
        r2_access_key: str | None,
        r2_secret_key: str | None,
        hf_token: str | None = None,
    ) -> str:
        load_code = """
from diffusers import AudioLDM2Pipeline
pipe = AudioLDM2Pipeline.from_pretrained(MODEL_ID, torch_dtype=dtype).to("cuda:0")
"""
        gen_code = """
generator = torch.Generator(device="cuda:0").manual_seed(int(seed))
with torch.inference_mode():
    res = pipe(
        CFG["prompt"],
        negative_prompt="low quality, distorted, speech, talking, music",
        num_inference_steps=int(sp["steps"]),
        audio_length_in_s=float(CFG["gen_duration"]),
        guidance_scale=float(sp["guidance_scale"]),
        generator=generator,
    )
audio_np = res.audios[0]
sr = 16000
"""
        return render_t4_sfx_colab_script(
            job_id=job_id,
            model_info=self.info,
            prompt=prompt,
            duration_seconds=duration_seconds,
            looping=looping,
            sampling_params=sampling_params,
            seeds=seeds,
            pip_packages=["diffusers", "transformers", "accelerate", "scipy", "soundfile", "boto3"],
            load_model_code=load_code,
            generate_variation_code=gen_code,
            r2_endpoint=r2_endpoint,
            r2_bucket=r2_bucket,
            r2_access_key=r2_access_key,
            r2_secret_key=r2_secret_key,
            hf_token=hf_token,
        )
