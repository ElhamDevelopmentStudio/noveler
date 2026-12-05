"""Maya1 (maya-research/maya1) 3B expressive character Voice Design adapter."""

from __future__ import annotations

from typing import Any

from app.services.voice_design_models.base import (
    VoiceDesignAdapter,
    VoiceDesignModelInfo,
    render_t4_colab_script,
)


class Maya1VoiceDesignAdapter(VoiceDesignAdapter):
    info = VoiceDesignModelInfo(
        id="maya1",
        name="Maya1",
        hf_repo="maya-research/maya1",
        tagline="3B character acting · 20+ inline tags",
        sample_rate=24000,
        vram_gb="~8 GB",
        languages="English",
        license="Apache 2.0",
        guidance_kind="sampling",
        guidance_label="Llama Sampling Focus",
        inline_tags=["<laugh>", "<whisper>", "<sigh>", "<gasp>", "<cry>", "<chuckle>"],
        is_default=False,
    )

    def map_guidance(self, guidance_scale: float) -> dict[str, Any]:
        """Map Guidance Scale [0.0..1.0] to Maya1 Llama autoregressive decoding kwargs.

        - 0.0 (Creative): temp=0.95, top_p=0.95, top_k=50, repetition_penalty=1.05
        - 0.5 (Balanced): temp=0.65, top_p=0.90, top_k=40, repetition_penalty=1.10
        - 1.0 (Strict):   temp=0.40, top_p=0.80, top_k=25, repetition_penalty=1.15
        """
        g = max(0.0, min(1.0, float(guidance_scale)))
        if g <= 0.5:
            t = g / 0.5
            temp = 0.95 + (0.65 - 0.95) * t
            top_p = 0.95 + (0.90 - 0.95) * t
            top_k = int(round(50 + (40 - 50) * t))
            rep = 1.05 + (1.10 - 1.05) * t
        else:
            t = (g - 0.5) / 0.5
            temp = 0.65 + (0.40 - 0.65) * t
            top_p = 0.90 + (0.80 - 0.90) * t
            top_k = int(round(40 + (25 - 40) * t))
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
from snac import SNAC
from transformers import AutoModelForCausalLM, AutoTokenizer

tokenizer = AutoTokenizer.from_pretrained(MODEL_ID)
model = AutoModelForCausalLM.from_pretrained(
    MODEL_ID,
    torch_dtype=dtype,
    device_map="cuda:0",
    attn_implementation="sdpa" if is_ampere_plus else "eager",
)
snac_model = SNAC.from_pretrained("hubertsiuzdak/snac_24khz").eval().to("cuda:0")

CODE_START_TOKEN_ID = 128257
CODE_END_TOKEN_ID = 128258
CODE_TOKEN_OFFSET = 128266
SNAC_MIN_ID = 128266
SNAC_MAX_ID = 156937
SNAC_TOKENS_PER_FRAME = 7
SOH_ID = 128259
EOH_ID = 128260
SOA_ID = 128261
BOS_ID = 128000
TEXT_EOT_ID = 128009

def decode_maya1_snac(token_ids):
    snac_tokens = [t for t in token_ids if SNAC_MIN_ID <= t <= SNAC_MAX_ID]
    frames = len(snac_tokens) // SNAC_TOKENS_PER_FRAME
    if frames == 0:
        return np.zeros(24000, dtype=np.float32)
    snac_tokens = snac_tokens[: frames * SNAC_TOKENS_PER_FRAME]
    l1, l2, l3 = [], [], []
    for i in range(frames):
        slots = snac_tokens[i * 7 : (i + 1) * 7]
        l1.append((slots[0] - CODE_TOKEN_OFFSET) % 4096)
        l2.extend([(slots[1] - CODE_TOKEN_OFFSET) % 4096, (slots[4] - CODE_TOKEN_OFFSET) % 4096])
        l3.extend([
            (slots[2] - CODE_TOKEN_OFFSET) % 4096,
            (slots[3] - CODE_TOKEN_OFFSET) % 4096,
            (slots[5] - CODE_TOKEN_OFFSET) % 4096,
            (slots[6] - CODE_TOKEN_OFFSET) % 4096,
        ])
    codes = [
        torch.tensor(l1, dtype=torch.long, device="cuda:0").unsqueeze(0),
        torch.tensor(l2, dtype=torch.long, device="cuda:0").unsqueeze(0),
        torch.tensor(l3, dtype=torch.long, device="cuda:0").unsqueeze(0),
    ]
    with torch.inference_mode():
        audio = snac_model.decode(codes)
    return audio.squeeze().float().cpu().numpy()
"""
        gen_code = """
desc_clean = CFG["prompt"].replace('"', "'").strip()
formatted_text = f'<description="{desc_clean}"> {CFG["preview_text"].strip()}'
text_ids = tokenizer.encode(formatted_text, add_special_tokens=False)
prompt_ids = [SOH_ID, BOS_ID] + text_ids + [TEXT_EOT_ID, EOH_ID, SOA_ID, CODE_START_TOKEN_ID]
input_ids = torch.tensor([prompt_ids], dtype=torch.long, device="cuda:0")

with torch.inference_mode():
    output_ids = model.generate(
        input_ids=input_ids,
        max_new_tokens=1536,
        do_sample=True,
        temperature=float(sp["temperature"]),
        top_p=float(sp["top_p"]),
        top_k=int(sp["top_k"]),
        repetition_penalty=float(sp["repetition_penalty"]),
        eos_token_id=CODE_END_TOKEN_ID,
        pad_token_id=tokenizer.eos_token_id,
    )
generated_tokens = output_ids[0, input_ids.shape[1]:].tolist()
audio_np = decode_maya1_snac(generated_tokens)
sr = 24000
"""
        return render_t4_colab_script(
            job_id=job_id,
            model_info=self.info,
            prompt=prompt,
            preview_text=preview_text,
            sampling_params=sampling_params,
            seeds=seeds,
            pip_packages=["transformers>=4.46.0", "accelerate", "snac", "soundfile", "boto3"],
            load_model_code=load_code,
            generate_variation_code=gen_code,
            r2_endpoint=r2_endpoint,
            r2_bucket=r2_bucket,
            r2_access_key=r2_access_key,
            r2_secret_key=r2_secret_key,
        )
