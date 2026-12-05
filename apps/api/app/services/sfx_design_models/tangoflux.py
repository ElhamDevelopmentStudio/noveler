"""TangoFlux (declare-lab/TangoFlux) 44.1 kHz flow-matching Text-to-SFX adapter."""

from __future__ import annotations

from typing import Any

from app.services.sfx_design_models.base import (
    SfxDesignAdapter,
    SfxModelInfo,
    render_t4_sfx_colab_script,
)


class TangoFluxSfxAdapter(SfxDesignAdapter):
    info = SfxModelInfo(
        id="tangoflux",
        name="TangoFlux",
        hf_repo="declare-lab/TangoFlux",
        tagline="44.1 kHz · Fast flow-matching Foley",
        sample_rate=44100,
        max_duration_seconds=30.0,
        vram_gb="~8 GB",
        channels=2,
        license="Apache 2.0",
        guidance_label="Flow CFG Scale",
        requires_hf_token=False,
        is_default=True,
    )

    def map_prompt_influence(self, prompt_influence: float) -> dict[str, Any]:
        """Map Prompt Influence [0.0..1.0] to TangoFlux CFG scale & flow steps.

        - 0.0 (Creative): guidance_scale=1.5, steps=25
        - 0.5 (Balanced): guidance_scale=3.5, steps=35
        - 1.0 (Strict):   guidance_scale=6.0, steps=50
        """
        p = max(0.0, min(1.0, float(prompt_influence)))
        if p <= 0.5:
            t = p / 0.5
            cfg = 1.5 + (3.5 - 1.5) * t
            steps = int(round(25 + (35 - 25) * t))
        else:
            t = (p - 0.5) / 0.5
            cfg = 3.5 + (6.0 - 3.5) * t
            steps = int(round(35 + (50 - 35) * t))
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
from tangoflux import TangoFluxInference
model = TangoFluxInference(name=MODEL_ID, device="cuda:0")
"""
        gen_code = """
gen_kwargs = {
    "steps": int(sp["steps"]),
    "duration": float(CFG["gen_duration"]),
}
sig = inspect.signature(model.generate)
if "guidance_scale" in sig.parameters:
    gen_kwargs["guidance_scale"] = float(sp["guidance_scale"])
with torch.inference_mode():
    audio_tensor = model.generate(CFG["prompt"], **gen_kwargs)
if hasattr(audio_tensor, "detach"):
    audio_np = audio_tensor.detach().float().cpu().numpy()
else:
    audio_np = np.asarray(audio_tensor, dtype=np.float32)
sr = 44100
"""
        return render_t4_sfx_colab_script(
            job_id=job_id,
            model_info=self.info,
            prompt=prompt,
            duration_seconds=duration_seconds,
            looping=looping,
            sampling_params=sampling_params,
            seeds=seeds,
            pip_packages=[
                "diffusers",
                "transformers",
                "accelerate",
                "einops",
                "safetensors",
                "huggingface_hub",
                "scipy",
                "soundfile",
                "boto3",
            ],
            no_deps_packages=["git+https://github.com/declare-lab/TangoFlux.git"],
            load_model_code=load_code,
            generate_variation_code=gen_code,
            r2_endpoint=r2_endpoint,
            r2_bucket=r2_bucket,
            r2_access_key=r2_access_key,
            r2_secret_key=r2_secret_key,
            hf_token=hf_token,
        )
