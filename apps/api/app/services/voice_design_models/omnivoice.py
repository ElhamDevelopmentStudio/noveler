"""k2-fsa OmniVoice (k2-fsa/OmniVoice) 600+ language ultra-fast Voice Design adapter."""

from __future__ import annotations

import re
from typing import Any

from app.services.voice_design_models.base import (
    VoiceDesignAdapter,
    VoiceDesignModelInfo,
    render_t4_colab_script,
)

VALID_OMNIVOICE_ENGLISH_ITEMS: frozenset[str] = frozenset(
    {
        "american accent",
        "australian accent",
        "british accent",
        "canadian accent",
        "child",
        "chinese accent",
        "elderly",
        "female",
        "high pitch",
        "indian accent",
        "japanese accent",
        "korean accent",
        "low pitch",
        "male",
        "middle-aged",
        "moderate pitch",
        "portuguese accent",
        "russian accent",
        "teenager",
        "very high pitch",
        "very low pitch",
        "whisper",
        "young adult",
    }
)


def map_prompt_to_omnivoice_instruct(prompt: str) -> str:
    """Convert any free-text voice description into OmniVoice's strict comma-separated whitelist.

    OmniVoice rejects arbitrary prose in `instruct=` and only accepts exact items from
    `VALID_OMNIVOICE_ENGLISH_ITEMS` separated by `", "`.
    """
    raw = (prompt or "").strip()
    if not raw:
        return "moderate pitch"

    # Fast path: if user already typed exact valid comma-separated OmniVoice tokens, preserve them
    raw_parts = [p.strip().lower() for p in raw.split(",") if p.strip()]
    if raw_parts and all(p in VALID_OMNIVOICE_ENGLISH_ITEMS for p in raw_parts):
        seen: list[str] = []
        for p in raw_parts:
            if p not in seen:
                seen.append(p)
        return ", ".join(seen)

    low = raw.lower()
    tokens: list[str] = []

    def _has_word(pattern: str) -> bool:
        return re.search(pattern, low) is not None

    # 1. Gender
    female_hits = len(
        re.findall(
            r"\b(female|woman|women|girl|lady|mother|grandmother|soprano|alto|she|her)\b", low
        )
    )
    male_hits = len(
        re.findall(
            r"\b(male|man|men|boy|gentleman|father|grandfather|baritone|bass|he|him|his)\b", low
        )
    )
    if female_hits > male_hits:
        tokens.append("female")
    elif male_hits > female_hits:
        tokens.append("male")

    # 2. Age
    if _has_word(r"\b(child|kid|little boy|little girl|young boy|young girl)\b"):
        tokens.append("child")
    elif _has_word(r"\b(teen|teenager|teenage|adolescent)\b"):
        tokens.append("teenager")
    elif _has_word(
        r"\b(elderly|old|older|aged|senior|grandmother|grandfather|ancient|60s|70s|80s)\b"
    ):
        tokens.append("elderly")
    elif _has_word(r"\b(middle[- ]aged|40s|50s|late 30s|mature)\b"):
        tokens.append("middle-aged")
    elif _has_word(r"\b(young adult|young|youthful|20s|early 30s|adult)\b"):
        tokens.append("young adult")

    # 3. Pitch
    if _has_word(r"\b(very low|very deep|booming|rumbling|sub[- ]bass|bass)\b"):
        tokens.append("very low pitch")
    elif _has_word(
        r"\b(low pitch|low register|low voice|low[- ]pitched|deep|baritone|gravelly|velvety low|raspy)\b"
    ):
        tokens.append("low pitch")
    elif _has_word(r"\b(very high|shrill|squeaky)\b"):
        tokens.append("very high pitch")
    elif _has_word(r"\b(high pitch|high[- ]pitched|soprano|bright|light voice)\b"):
        tokens.append("high pitch")
    else:
        tokens.append("moderate pitch")

    # 4. Accent
    accent_rules = [
        (
            r"\b(british|uk|english accent|london|cockney|posh|received pronunciation)\b",
            "british accent",
        ),
        (r"\b(australian|aussie)\b", "australian accent"),
        (r"\b(canadian)\b", "canadian accent"),
        (r"\b(indian|hindi)\b", "indian accent"),
        (r"\b(japanese)\b", "japanese accent"),
        (r"\b(korean)\b", "korean accent"),
        (r"\b(chinese|mandarin|cantonese)\b", "chinese accent"),
        (r"\b(portuguese|brazilian)\b", "portuguese accent"),
        (r"\b(russian|slavic)\b", "russian accent"),
        (r"\b(american|southern|texas|midwest|new york|us accent)\b", "american accent"),
    ]
    for pat, label in accent_rules:
        if _has_word(pat):
            tokens.append(label)
            break

    # 5. Whisper style
    if _has_word(r"\b(whisper|whispering|whispered|hushed)\b"):
        tokens.append("whisper")

    # Guarantee every token is strictly valid
    clean_tokens = [t for t in dict.fromkeys(tokens) if t in VALID_OMNIVOICE_ENGLISH_ITEMS]
    return ", ".join(clean_tokens) if clean_tokens else "moderate pitch"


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
        resolved_instruct = map_prompt_to_omnivoice_instruct(prompt)
        enriched_params = {**sampling_params, "resolved_instruct": resolved_instruct}

        load_code = """
from omnivoice import OmniVoice
model = OmniVoice.from_pretrained(MODEL_ID, device_map="cuda:0", dtype=dtype)
default_sr = int(getattr(model, "sample_rate", 24000))
"""
        gen_code = """
gen_kwargs = {
    "text": CFG["preview_text"],
    "instruct": sp["resolved_instruct"],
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
            sampling_params=enriched_params,
            seeds=seeds,
            pip_packages=["omnivoice", "soundfile", "boto3"],
            load_model_code=load_code,
            generate_variation_code=gen_code,
            r2_endpoint=r2_endpoint,
            r2_bucket=r2_bucket,
            r2_access_key=r2_access_key,
            r2_secret_key=r2_secret_key,
        )
