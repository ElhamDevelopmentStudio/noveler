"""Spark-TTS 0.5B (SparkAudio/Spark-TTS-0.5B) ultra-fast BiCodec Voice Creation adapter."""

from __future__ import annotations

from typing import Any

from app.services.voice_design_models.base import (
    VoiceDesignAdapter,
    VoiceDesignModelInfo,
    render_t4_colab_script,
)


def extract_spark_attributes_from_prompt(prompt: str) -> dict[str, str]:
    """Derive Spark-TTS structured CoT attributes (gender, pitch, speed) from free-text prompt."""
    low = (prompt or "").lower()

    # Gender
    female_hits = sum(
        1
        for k in (
            "female",
            "woman",
            "girl",
            "lady",
            "mother",
            "grandmother",
            "she ",
            "her ",
            "soprano",
            "alto",
        )
        if k in low
    )
    male_hits = sum(
        1
        for k in (
            "male",
            "man",
            "boy",
            "gentleman",
            "father",
            "grandfather",
            "he ",
            "his ",
            "baritone",
            "bass",
        )
        if k in low
    )
    gender = "female" if female_hits > male_hits else "male"

    # Pitch
    if any(k in low for k in ("very deep", "very low", "bass", "booming", "rumbling")):
        pitch = "very_low"
    elif any(k in low for k in ("deep", "low", "gravelly", "baritone", "raspy", "warm low")):
        pitch = "low"
    elif any(k in low for k in ("very high", "shrill", "squeaky", "child")):
        pitch = "very_high"
    elif any(k in low for k in ("high", "bright", "light", "youthful", "soprano")):
        pitch = "high"
    else:
        pitch = "moderate"

    # Speed
    if any(k in low for k in ("very slow", "halting", "lethargic")):
        speed = "very_low"
    elif any(k in low for k in ("slow", "calm", "deliberate", "measured", "relaxed", "unhurried")):
        speed = "low"
    elif any(k in low for k in ("very fast", "rapid", "frantic", "breathless")):
        speed = "very_high"
    elif any(k in low for k in ("fast", "quick", "energetic", "brisk", "excited", "upbeat")):
        speed = "high"
    else:
        speed = "moderate"

    return {"gender": gender, "pitch": pitch, "speed": speed}


class SparkTTSVoiceDesignAdapter(VoiceDesignAdapter):
    info = VoiceDesignModelInfo(
        id="spark-tts-0.5b",
        name="Spark-TTS 0.5B",
        hf_repo="SparkAudio/Spark-TTS-0.5B",
        tagline="Ultra-fast ~4 GB · CoT attributes",
        sample_rate=16000,
        vram_gb="~4 GB",
        languages="EN & ZH",
        license="Apache 2.0",
        guidance_kind="sampling",
        guidance_label="CoT Sampling Focus",
        inline_tags=[],
        is_default=False,
    )

    def map_guidance(self, guidance_scale: float) -> dict[str, Any]:
        """Map Guidance Scale [0.0..1.0] to Spark-TTS Qwen2.5-0.5B sampling kwargs."""
        g = max(0.0, min(1.0, float(guidance_scale)))
        if g <= 0.5:
            t = g / 0.5
            temp = 0.95 + (0.80 - 0.95) * t
            top_p = 0.95 + (0.90 - 0.95) * t
            top_k = int(round(50 + (40 - 50) * t))
        else:
            t = (g - 0.5) / 0.5
            temp = 0.80 + (0.55 - 0.80) * t
            top_p = 0.90 + (0.80 - 0.90) * t
            top_k = int(round(40 + (25 - 40) * t))

        return {
            "guidance_scale": round(g, 2),
            "temperature": round(temp, 3),
            "top_p": round(top_p, 3),
            "top_k": top_k,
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
        attrs = extract_spark_attributes_from_prompt(prompt)
        enriched_params = {**sampling_params, **attrs}

        load_code = """
from huggingface_hub import snapshot_download
from spark_tts_lib import SparkTTS

model_dir = snapshot_download(MODEL_ID)
model = SparkTTS(model_dir=model_dir, device="cuda:0")
"""
        gen_code = """
gen_kwargs = {
    "text": CFG["preview_text"],
    "gender": sp["gender"],
    "pitch": sp["pitch"],
    "speed": sp["speed"],
}
sig = inspect.signature(model.inference)
if "temperature" in sig.parameters:
    gen_kwargs["temperature"] = float(sp["temperature"])
if "top_p" in sig.parameters:
    gen_kwargs["top_p"] = float(sp["top_p"])
if "top_k" in sig.parameters:
    gen_kwargs["top_k"] = int(sp["top_k"])

with torch.inference_mode():
    audio_np = model.inference(**gen_kwargs)
sr = 16000
"""
        return render_t4_colab_script(
            job_id=job_id,
            model_info=self.info,
            prompt=prompt,
            preview_text=preview_text,
            sampling_params=enriched_params,
            seeds=seeds,
            pip_packages=[
                "transformers",
                "accelerate",
                "einops",
                "einx",
                "omegaconf",
                "huggingface_hub",
                "safetensors",
                "soundfile",
                "boto3",
            ],
            no_deps_packages=["spark-tts-lib"],
            load_model_code=load_code,
            generate_variation_code=gen_code,
            r2_endpoint=r2_endpoint,
            r2_bucket=r2_bucket,
            r2_access_key=r2_access_key,
            r2_secret_key=r2_secret_key,
        )
