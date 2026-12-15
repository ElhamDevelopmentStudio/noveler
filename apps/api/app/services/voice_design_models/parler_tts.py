"""Parler-TTS Large v1 (parler-tts/parler-tts-large-v1) 44.1 kHz acoustic Voice Design adapter."""

from __future__ import annotations

from typing import Any

from app.services.voice_design_models.base import (
    VoiceDesignAdapter,
    VoiceDesignModelInfo,
    render_t4_colab_script,
)


class ParlerTTSLargeAdapter(VoiceDesignAdapter):
    info = VoiceDesignModelInfo(
        id="parler-tts-large",
        name="Parler-TTS Large v1",
        hf_repo="parler-tts/parler-tts-large-v1",
        tagline="44.1 kHz · Studio acoustic control",
        sample_rate=44100,
        vram_gb="~9 GB",
        languages="English",
        license="Apache 2.0",
        guidance_kind="sampling",
        guidance_label="Decoder Sampling Focus",
        inline_tags=[],
        is_default=False,
    )

    def map_guidance(self, guidance_scale: float) -> dict[str, Any]:
        """Map Guidance Scale [0.0..1.0] to Parler-TTS decoder sampling kwargs.

        - 0.0 (Creative): temp=1.10, top_p=0.95, top_k=50
        - 0.5 (Balanced): temp=0.85, top_p=0.90, top_k=40
        - 1.0 (Strict):   temp=0.60, top_p=0.80, top_k=25
        """
        g = max(0.0, min(1.0, float(guidance_scale)))
        if g <= 0.5:
            t = g / 0.5
            temp = 1.10 + (0.85 - 1.10) * t
            top_p = 0.95 + (0.90 - 0.95) * t
            top_k = int(round(50 + (40 - 50) * t))
        else:
            t = (g - 0.5) / 0.5
            temp = 0.85 + (0.60 - 0.85) * t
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
        load_code = """
from parler_tts import ParlerTTSForConditionalGeneration
from transformers import AutoTokenizer

tokenizer = AutoTokenizer.from_pretrained(MODEL_ID)
model = ParlerTTSForConditionalGeneration.from_pretrained(
    MODEL_ID,
    torch_dtype=dtype,
).to("cuda:0")
default_sr = int(getattr(model.config, "sampling_rate", 44100))
"""
        gen_code = """
desc_inputs = tokenizer(CFG["prompt"], return_tensors="pt").to("cuda:0")
prompt_inputs = tokenizer(CFG["preview_text"], return_tensors="pt").to("cuda:0")
with torch.inference_mode():
    generation = model.generate(
        input_ids=desc_inputs.input_ids,
        attention_mask=desc_inputs.attention_mask,
        prompt_input_ids=prompt_inputs.input_ids,
        prompt_attention_mask=prompt_inputs.attention_mask,
        do_sample=True,
        temperature=float(sp["temperature"]),
        top_p=float(sp["top_p"]),
        top_k=int(sp["top_k"]),
    )
audio_np = generation.float().cpu().numpy().squeeze()
sr = default_sr
"""
        return render_t4_colab_script(
            job_id=job_id,
            model_info=self.info,
            prompt=prompt,
            preview_text=preview_text,
            sampling_params=sampling_params,
            seeds=seeds,
            pip_packages=[
                "transformers",
                "accelerate",
                "sentencepiece",
                "protobuf",
                "descript-audio-codec",
                "soundfile",
                "boto3",
            ],
            no_deps_packages=["git+https://github.com/huggingface/parler-tts.git"],
            load_model_code=load_code,
            generate_variation_code=gen_code,
            r2_endpoint=r2_endpoint,
            r2_bucket=r2_bucket,
            r2_access_key=r2_access_key,
            r2_secret_key=r2_secret_key,
        )
