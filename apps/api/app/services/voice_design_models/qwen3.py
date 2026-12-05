"""Qwen3-TTS-12Hz-1.7B-VoiceDesign adapter."""

from __future__ import annotations

from typing import Any

from app.services.voice_design_models.base import (
    VoiceDesignAdapter,
    VoiceDesignModelInfo,
    render_t4_colab_script,
)


class Qwen3VoiceDesignAdapter(VoiceDesignAdapter):
    info = VoiceDesignModelInfo(
        id="qwen3-voicedesign",
        name="Qwen3-TTS VoiceDesign",
        hf_repo="Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign",
        tagline="Balanced multilingual prompt adherence",
        sample_rate=24000,
        vram_gb="~6 GB",
        languages="10 languages",
        license="Apache 2.0",
        guidance_kind="sampling",
        guidance_label="Sampling Focus",
        inline_tags=[],
        is_default=True,
    )

    def map_guidance(self, guidance_scale: float) -> dict[str, Any]:
        """Map Guidance Scale [0.0..1.0] to Qwen3-TTS autoregressive decoding kwargs.

        - 0.0 (Creative): temp=1.00, top_p=0.95, top_k=50, repetition_penalty=1.02
        - 0.5 (Balanced): temp=0.80, top_p=0.90, top_k=40, repetition_penalty=1.05
        - 1.0 (Strict):   temp=0.55, top_p=0.80, top_k=25, repetition_penalty=1.08
        """
        g = max(0.0, min(1.0, float(guidance_scale)))
        if g <= 0.5:
            t = g / 0.5
            temp = 1.00 + (0.80 - 1.00) * t
            top_p = 0.95 + (0.90 - 0.95) * t
            top_k = int(round(50 + (40 - 50) * t))
            rep = 1.02 + (1.05 - 1.02) * t
        else:
            t = (g - 0.5) / 0.5
            temp = 0.80 + (0.55 - 0.80) * t
            top_p = 0.90 + (0.80 - 0.90) * t
            top_k = int(round(40 + (25 - 40) * t))
            rep = 1.05 + (1.08 - 1.05) * t

        return {
            "guidance_scale": round(g, 2),
            "temperature": round(temp, 3),
            "top_p": round(top_p, 3),
            "top_k": top_k,
            "repetition_penalty": round(rep, 3),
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
from qwen_tts import Qwen3TTSModel
model = Qwen3TTSModel.from_pretrained(MODEL_ID, device_map="cuda:0", dtype=dtype)
"""
        gen_code = """
with torch.inference_mode():
    wavs, sr = model.generate_voice_design(
        text=CFG["preview_text"],
        language="English",
        instruct=CFG["prompt"],
        temperature=float(sp["temperature"]),
        top_p=float(sp["top_p"]),
        top_k=int(sp["top_k"]),
        repetition_penalty=float(sp["repetition_penalty"]),
        max_new_tokens=1536,
    )
audio_np = wavs[0]
"""
        return render_t4_colab_script(
            job_id=job_id,
            model_info=self.info,
            prompt=prompt,
            preview_text=preview_text,
            sampling_params=sampling_params,
            seeds=seeds,
            pip_packages=["qwen-tts", "soundfile", "boto3"],
            load_model_code=load_code,
            generate_variation_code=gen_code,
            r2_endpoint=r2_endpoint,
            r2_bucket=r2_bucket,
            r2_access_key=r2_access_key,
            r2_secret_key=r2_secret_key,
        )
