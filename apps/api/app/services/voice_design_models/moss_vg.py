"""MOSS-VoiceGenerator (OpenMOSS-Team/MOSS-VoiceGenerator) with T4 staged CPU offload."""

from __future__ import annotations

from typing import Any

from app.services.voice_design_models.base import (
    VoiceDesignAdapter,
    VoiceDesignModelInfo,
    render_t4_colab_script,
)


class MOSSVoiceGeneratorAdapter(VoiceDesignAdapter):
    info = VoiceDesignModelInfo(
        id="moss-voicegenerator",
        name="MOSS-VoiceGenerator",
        hf_repo="OpenMOSS-Team/MOSS-VoiceGenerator",
        tagline="Free-form timbre · T4 staged offload",
        sample_rate=24000,
        vram_gb="~8 GB (offload)",
        languages="EN, ZH & multi",
        license="Apache 2.0",
        guidance_kind="sampling",
        guidance_label="Audio Token Focus",
        inline_tags=[],
        is_default=False,
    )

    def map_guidance(self, guidance_scale: float) -> dict[str, Any]:
        """Map Guidance Scale [0.0..1.0] to MOSS-VoiceGenerator audio decoding kwargs.

        - 0.0 (Creative): audio_temperature=1.60, audio_top_p=0.85, audio_top_k=60, audio_repetition_penalty=1.05
        - 0.5 (Balanced): audio_temperature=1.20, audio_top_p=0.70, audio_top_k=50, audio_repetition_penalty=1.10
        - 1.0 (Strict):   audio_temperature=0.80, audio_top_p=0.55, audio_top_k=30, audio_repetition_penalty=1.15
        """
        g = max(0.0, min(1.0, float(guidance_scale)))
        if g <= 0.5:
            t = g / 0.5
            temp = 1.60 + (1.20 - 1.60) * t
            top_p = 0.85 + (0.70 - 0.85) * t
            top_k = int(round(60 + (50 - 60) * t))
            rep = 1.05 + (1.10 - 1.05) * t
        else:
            t = (g - 0.5) / 0.5
            temp = 1.20 + (0.80 - 1.20) * t
            top_p = 0.70 + (0.55 - 0.70) * t
            top_k = int(round(50 + (30 - 50) * t))
            rep = 1.10 + (1.15 - 1.10) * t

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
from transformers import AutoModel, AutoProcessor

torch.backends.cuda.enable_cudnn_sdp(False)
torch.backends.cuda.enable_flash_sdp(bool(is_ampere_plus))

processor = AutoProcessor.from_pretrained(MODEL_ID, trust_remote_code=True)
model = AutoModel.from_pretrained(
    MODEL_ID,
    torch_dtype=dtype,
    trust_remote_code=True,
).to("cuda:0")
default_sr = int(getattr(getattr(processor, "audio_tokenizer", None), "sampling_rate", 24000))
"""
        gen_code = """
# Ensure talker is on GPU for token generation
model.to("cuda:0")
conversation = [
    processor.build_user_message(
        text=CFG["preview_text"],
        instruction=CFG["prompt"],
    )
]
batch = processor(conversation, mode="generation")
input_ids = batch["input_ids"].to("cuda:0")
attention_mask = batch["attention_mask"].to("cuda:0")

with torch.inference_mode():
    outputs = model.generate(
        input_ids=input_ids,
        attention_mask=attention_mask,
        audio_temperature=float(sp["temperature"]),
        audio_top_p=float(sp["top_p"]),
        audio_top_k=int(sp["top_k"]),
        audio_repetition_penalty=float(sp["repetition_penalty"]),
    )

# T4 Staged Offload: free ~6GB talker VRAM before running codec decoder
model.to("cpu")
if torch.cuda.is_available():
    torch.cuda.empty_cache()

decoded = processor.decode(outputs)
msg = decoded[0]
audio_tensor = msg.audio_codes_list[0]
if hasattr(audio_tensor, "detach"):
    audio_np = audio_tensor.detach().float().cpu().numpy()
else:
    audio_np = np.asarray(audio_tensor, dtype=np.float32)
sr = default_sr
"""
        return render_t4_colab_script(
            job_id=job_id,
            model_info=self.info,
            prompt=prompt,
            preview_text=preview_text,
            sampling_params=sampling_params,
            seeds=seeds,
            pip_packages=["transformers>=4.46.0", "accelerate", "torchaudio", "soundfile", "boto3"],
            load_model_code=load_code,
            generate_variation_code=gen_code,
            r2_endpoint=r2_endpoint,
            r2_bucket=r2_bucket,
            r2_access_key=r2_access_key,
            r2_secret_key=r2_secret_key,
        )
