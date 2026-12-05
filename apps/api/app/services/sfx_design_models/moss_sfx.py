"""MOSS-SoundEffect (OpenMOSS-Team/MOSS-SoundEffect) with T4 staged CPU offload."""

from __future__ import annotations

from typing import Any

from app.services.sfx_design_models.base import (
    SfxDesignAdapter,
    SfxModelInfo,
    render_t4_sfx_colab_script,
)


class MOSSSoundEffectAdapter(SfxDesignAdapter):
    info = SfxModelInfo(
        id="moss-soundeffect",
        name="MOSS-SoundEffect",
        hf_repo="OpenMOSS-Team/MOSS-SoundEffect",
        tagline="24 kHz · Film & game Foley (T4 offload)",
        sample_rate=24000,
        max_duration_seconds=20.0,
        vram_gb="~8 GB (offload)",
        channels=1,
        license="Apache 2.0",
        guidance_label="Audio Token Focus",
        requires_hf_token=False,
        is_default=False,
    )

    def map_prompt_influence(self, prompt_influence: float) -> dict[str, Any]:
        p = max(0.0, min(1.0, float(prompt_influence)))
        if p <= 0.5:
            t = p / 0.5
            temp = 1.50 + (1.10 - 1.50) * t
            top_p = 0.88 + (0.75 - 0.88) * t
            top_k = int(round(60 + (45 - 60) * t))
        else:
            t = (p - 0.5) / 0.5
            temp = 1.10 + (0.70 - 1.10) * t
            top_p = 0.75 + (0.55 - 0.75) * t
            top_k = int(round(45 + (25 - 45) * t))
        return {
            "prompt_influence": round(p, 2),
            "temperature": round(temp, 3),
            "top_p": round(top_p, 3),
            "top_k": top_k,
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
model.to("cuda:0")
conversation = [
    processor.build_user_message(
        ambient_sound=CFG["prompt"],
        tokens=int(round(float(CFG["gen_duration"]) * 12.5)),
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
    )

# T4 staged offload before codec decode
model.to("cpu")
if torch.cuda.is_available():
    torch.cuda.empty_cache()

decoded = processor.decode(outputs)
audio_tensor = decoded[0].audio_codes_list[0]
audio_np = audio_tensor.detach().float().cpu().numpy() if hasattr(audio_tensor, "detach") else np.asarray(audio_tensor, dtype=np.float32)
sr = default_sr
"""
        return render_t4_sfx_colab_script(
            job_id=job_id,
            model_info=self.info,
            prompt=prompt,
            duration_seconds=duration_seconds,
            looping=looping,
            sampling_params=sampling_params,
            seeds=seeds,
            pip_packages=["transformers>=4.46.0", "accelerate", "torchaudio", "soundfile", "boto3"],
            load_model_code=load_code,
            generate_variation_code=gen_code,
            r2_endpoint=r2_endpoint,
            r2_bucket=r2_bucket,
            r2_access_key=r2_access_key,
            r2_secret_key=r2_secret_key,
            hf_token=hf_token,
        )
