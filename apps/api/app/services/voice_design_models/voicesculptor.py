"""VoiceSculptor-VD (ASLP-lab/VoiceSculptor-VD) LLaSA-3B + XCodec2 with T4 staged offload."""

from __future__ import annotations

from typing import Any

from app.services.voice_design_models.base import (
    VoiceDesignAdapter,
    VoiceDesignModelInfo,
    render_t4_colab_script,
)


class VoiceSculptorVDAdapter(VoiceDesignAdapter):
    info = VoiceDesignModelInfo(
        id="voicesculptor-vd",
        name="VoiceSculptor-VD",
        hf_repo="ASLP-lab/VoiceSculptor-VD",
        tagline="3B InstructTTS leader · EN & ZH",
        sample_rate=16000,
        vram_gb="~9 GB (offload)",
        languages="EN & ZH",
        license="Apache 2.0",
        guidance_kind="sampling",
        guidance_label="LLaSA Sampling Focus",
        inline_tags=[],
        is_default=False,
    )

    def map_guidance(self, guidance_scale: float) -> dict[str, Any]:
        """Map Guidance Scale [0.0..1.0] to VoiceSculptor LLaSA-3B sampling kwargs."""
        g = max(0.0, min(1.0, float(guidance_scale)))
        if g <= 0.5:
            t = g / 0.5
            temp = 1.00 + (0.80 - 1.00) * t
            top_p = 0.95 + (0.90 - 0.95) * t
            top_k = int(round(50 + (40 - 50) * t))
            rep = 1.05 + (1.10 - 1.05) * t
        else:
            t = (g - 0.5) / 0.5
            temp = 0.80 + (0.55 - 0.80) * t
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
import re
from transformers import AutoModelForCausalLM, AutoTokenizer
from xcodec2.modeling_xcodec2 import XCodec2Model

tokenizer = AutoTokenizer.from_pretrained(MODEL_ID)
llm = AutoModelForCausalLM.from_pretrained(
    MODEL_ID,
    torch_dtype=dtype,
    attn_implementation="sdpa" if is_ampere_plus else "eager",
).to("cuda:0")
codec = XCodec2Model.from_pretrained("HKUSTAudio/xcodec2").eval().to("cpu")

def ids_to_speech_tokens(token_strs):
    vals = []
    for s in token_strs:
        m = re.search(r"<\\|s_(\\d+)\\|>", s)
        if m:
            vals.append(int(m.group(1)))
    return vals
"""
        gen_code = """
# Ensure LLaSA-3B is on GPU and XCodec2 is on CPU
codec.to("cpu")
llm.to("cuda:0")
if torch.cuda.is_available():
    torch.cuda.empty_cache()

user_prompt = (
    f"Convert the text to speech based on the instruction.\\n"
    f"Instruction: {CFG['prompt'].strip()}\\n"
    f"Text: {CFG['preview_text'].strip()}"
)
chat = [
    {"role": "user", "content": user_prompt},
    {"role": "assistant", "content": "<|SPEECH_GENERATION_START|>"},
]
input_ids = tokenizer.apply_chat_template(
    chat,
    tokenize=True,
    return_tensors="pt",
    continue_final_message=True,
).to("cuda:0")

speech_end_id = tokenizer.convert_tokens_to_ids("<|SPEECH_GENERATION_END|>")
with torch.inference_mode():
    outputs = llm.generate(
        input_ids,
        max_new_tokens=1536,
        eos_token_id=speech_end_id,
        do_sample=True,
        temperature=float(sp["temperature"]),
        top_p=float(sp["top_p"]),
        top_k=int(sp["top_k"]),
        repetition_penalty=float(sp["repetition_penalty"]),
    )
generated = outputs[0][input_ids.shape[1]:-1]
token_strs = tokenizer.batch_decode(generated, skip_special_tokens=False)
speech_ids = ids_to_speech_tokens(token_strs)

# T4 Staged Offload: move 3B LLM to CPU before running XCodec2 decoder
llm.to("cpu")
if torch.cuda.is_available():
    torch.cuda.empty_cache()
codec.to("cuda:0")

if speech_ids:
    vq_code = torch.tensor(speech_ids, dtype=torch.long, device="cuda:0").unsqueeze(0).unsqueeze(0)
    with torch.inference_mode():
        audio_tensor = codec.decode_code(vq_code)
    audio_np = audio_tensor.squeeze().float().cpu().numpy()
else:
    audio_np = np.zeros(16000, dtype=np.float32)
sr = 16000
"""
        return render_t4_colab_script(
            job_id=job_id,
            model_info=self.info,
            prompt=prompt,
            preview_text=preview_text,
            sampling_params=sampling_params,
            seeds=seeds,
            pip_packages=[
                "transformers>=4.46.0",
                "accelerate",
                "einops",
                "huggingface_hub",
                "safetensors",
                "soundfile",
                "boto3",
            ],
            no_deps_packages=["xcodec2"],
            load_model_code=load_code,
            generate_variation_code=gen_code,
            r2_endpoint=r2_endpoint,
            r2_bucket=r2_bucket,
            r2_access_key=r2_access_key,
            r2_secret_key=r2_secret_key,
        )
