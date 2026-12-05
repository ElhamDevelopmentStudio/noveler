"""k2-fsa OmniVoice (k2-fsa/OmniVoice) 600+ language ultra-fast Voice Design adapter."""

from __future__ import annotations

from typing import Any

from app.services.voice_design_models.base import (
    VoiceDesignAdapter,
    VoiceDesignModelInfo,
    render_t4_colab_script,
)


class OmniVoiceDesignAdapter(VoiceDesignAdapter):
    info = VoiceDesignModelInfo(
        id="omnivoice",
        name="OmniVoice",
        hf_repo="k2-fsa/OmniVoice",
        tagline="600+ langs · Ultra-fast ~2 GB",
        sample_rate=24000,
        vram_gb="~2 GB",
        languages="600+ languages",
        license="Apache 2.0",
        guidance_kind="diffusion_cfg",
        guidance_label="Diffusion CFG",
        inline_tags=["[laughter]", "[sigh]", "[chuckle]", "[cough]"],
        is_default=False,
    )

    def map_guidance(self, guidance_scale: float) -> dict[str, Any]:
        """Map Guidance Scale [0.0..1.0] to OmniVoice diffusion LM CFG & step count.

        - 0.0 (Creative): cfg_value=1.50, num_step=24
        - 0.5 (Balanced): cfg_value=2.50, num_step=32
        - 1.0 (Strict):   cfg_value=4.00, num_step=40
        """
        g = max(0.0, min(1.0, float(guidance_scale)))
        if g <= 0.5:
            t = g / 0.5
            cfg_value = 1.50 + (2.50 - 1.50) * t
            num_step = int(round(24 + (32 - 24) * t))
        else:
            t = (g - 0.5) / 0.5
            cfg_value = 2.50 + (4.00 - 2.50) * t
            num_step = int(round(32 + (40 - 32) * t))

        return {
            "guidance_scale": round(g, 2),
            "cfg_value": round(cfg_value, 2),
            "num_step": num_step,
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
from omnivoice import OmniVoice
model = OmniVoice.from_pretrained(MODEL_ID, device_map="cuda:0", dtype=dtype)
default_sr = int(getattr(model, "sample_rate", 24000))
"""
        gen_code = """
gen_kwargs = {
    "text": CFG["preview_text"],
    "instruct": CFG["prompt"],
}
sig = inspect.signature(model.generate)
if "guidance_scale" in sig.parameters:
    gen_kwargs["guidance_scale"] = float(sp["cfg_value"])
elif "cfg_scale" in sig.parameters:
    gen_kwargs["cfg_scale"] = float(sp["cfg_value"])
if "num_step" in sig.parameters:
    gen_kwargs["num_step"] = int(sp["num_step"])
elif "num_steps" in sig.parameters:
    gen_kwargs["num_steps"] = int(sp["num_step"])

with torch.inference_mode():
    out = model.generate(**gen_kwargs)

if isinstance(out, tuple) and len(out) == 2:
    wav_candidate, sr = out[0], int(out[1])
else:
    wav_candidate, sr = out, default_sr

if isinstance(wav_candidate, (list, tuple)):
    wav_candidate = wav_candidate[0]
if hasattr(wav_candidate, "detach"):
    wav_candidate = wav_candidate.detach().cpu().numpy()
audio_np = wav_candidate
"""
        return render_t4_colab_script(
            job_id=job_id,
            model_info=self.info,
            prompt=prompt,
            preview_text=preview_text,
            sampling_params=sampling_params,
            seeds=seeds,
            pip_packages=["omnivoice", "soundfile", "boto3"],
            load_model_code=load_code,
            generate_variation_code=gen_code,
            r2_endpoint=r2_endpoint,
            r2_bucket=r2_bucket,
            r2_access_key=r2_access_key,
            r2_secret_key=r2_secret_key,
        )
