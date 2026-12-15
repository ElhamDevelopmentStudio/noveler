from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class TTSModelCapabilities:
    """Declarative capability matrix for a Studio TTS engine."""

    supports_voice_cloning: bool = True
    supports_style_instructions: bool = False
    supports_speed_control: bool = False
    supports_multilingual: bool = False
    language_count: int = 1
    native_reaction_tags: tuple[str, ...] = ()
    supports_local_mlx: bool = False
    supports_local_audiocpp: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class TTSModelSpec:
    id: str
    name: str
    dataset_slug: str
    size_mb: int
    vram_mb: int
    description: str
    is_default: bool = False
    download_urls: dict[str, str] = field(default_factory=dict)
    wheels_needed: list[str] = field(default_factory=list)
    capabilities: TTSModelCapabilities = field(default_factory=TTSModelCapabilities)


# Inline SSML-lite tags that must NEVER be stripped by the reaction-tag normalizer
_SSML_PRESERVE_TAG_RE = re.compile(
    r"^/?(?:slow|fast|emphasis|spell)$|^pause(?:\s+\d+(?:\.\d+)?\s*(?:ms|s))?$",
    flags=re.IGNORECASE,
)

# Bracketed reaction/delivery tags (e.g. [whisper], [sigh], [laugh], [gasp], [chuckle])
_REACTION_TAG_RE = re.compile(r"\[([A-Za-z][A-Za-z0-9 _-]{0,31})\]")

# Known performance/delivery cues that can be safely extracted for style-instruction engines
_KNOWN_DELIVERY_CUES: frozenset[str] = frozenset(
    {
        "whisper",
        "whispering",
        "sigh",
        "sighing",
        "laugh",
        "laughing",
        "chuckle",
        "chuckling",
        "giggle",
        "gasp",
        "gasping",
        "cough",
        "coughing",
        "clear throat",
        "sob",
        "sobbing",
        "cry",
        "crying",
        "yawn",
        "yawning",
        "groan",
        "groaning",
        "pant",
        "panting",
        "snort",
        "shiver",
        "tremble",
        "shout",
        "shouting",
        "murmur",
        "mutter",
        "laughter",
        "breath",
        "sniff",
        "shush",
        "scoff",
        "grunt",
        "hum",
        "scream",
        "cackle",
        "snicker",
        "mumble",
    }
)


TTS_MODELS_CATALOG: dict[str, TTSModelSpec] = {
    "qwen3-tts": TTSModelSpec(
        id="qwen3-tts",
        name="Qwen3-TTS 1.7B Base",
        dataset_slug="novelova-qwen3tts",
        size_mb=4600,
        vram_mb=9500,
        description="High-fidelity 24 kHz zero-shot voice cloning (Qwen3-TTS-12Hz-1.7B-Base) with crisp English pronunciation and expressive character fidelity. Default Studio engine.",
        is_default=True,
        wheels_needed=[
            "boto3",
            "soundfile",
            "faster-qwen3-tts",
            "qwen-tts",
            "openai-whisper",
            "inflect",
        ],
        capabilities=TTSModelCapabilities(
            supports_voice_cloning=True,
            supports_style_instructions=False,
            supports_speed_control=False,
            supports_multilingual=True,
            language_count=10,
            native_reaction_tags=(),
            supports_local_mlx=True,
            supports_local_audiocpp=True,
        ),
    ),
    "kokoro-82m": TTSModelSpec(
        id="kokoro-82m",
        name="Kokoro-82M",
        dataset_slug="novelova-runtime-core",
        size_mb=360,
        vram_mb=1000,
        description="Ultra-fast neural speech synthesis at ~50x real-time speed.",
        is_default=False,
        download_urls={
            "kokoro-v1.0.onnx": "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.1/kokoro-v1.0.onnx",
            "voices-v1.0.bin": "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.1/voices-v1.0.bin",
        },
        wheels_needed=["boto3", "kokoro-onnx", "soundfile"],
        capabilities=TTSModelCapabilities(
            supports_voice_cloning=False,
            supports_style_instructions=False,
            supports_speed_control=True,
            supports_multilingual=True,
            language_count=8,
            native_reaction_tags=(),
            supports_local_mlx=True,
            supports_local_audiocpp=True,
        ),
    ),
    "chatterbox-turbo": TTSModelSpec(
        id="chatterbox-turbo",
        name="Chatterbox-Turbo",
        dataset_slug="novelova-chatterbox",
        size_mb=1850,
        vram_mb=3500,
        description="High-fidelity conversational and emotive audiobook narrator with rich dynamic pacing.",
        wheels_needed=["boto3", "soundfile"],
        capabilities=TTSModelCapabilities(
            supports_voice_cloning=True,
            supports_style_instructions=False,
            supports_speed_control=False,
            supports_multilingual=False,
            language_count=1,
            native_reaction_tags=("laugh", "chuckle", "sigh", "gasp", "cough", "clear throat"),
            supports_local_mlx=False,
            supports_local_audiocpp=True,
        ),
    ),
    "cosyvoice-3": TTSModelSpec(
        id="cosyvoice-3",
        name="Fun-CosyVoice 3.0 Studio",
        dataset_slug="novelova-cosyvoice3",
        size_mb=4200,
        vram_mb=4500,
        description="Instruction-guided zero-shot voice cloning (24 kHz) with crisp English pronunciation, natural pacing, and per-line style direction.",
        wheels_needed=[
            "boto3",
            "soundfile",
            "conformer==0.3.2",
            "diffusers",
            "hydra-core",
            "HyperPyYAML",
            "inflect",
            "librosa",
            "lightning",
            "modelscope",
            "omegaconf",
            "onnxruntime-gpu",
            "openai-whisper",
            "transformers==4.51.3",
        ],
        capabilities=TTSModelCapabilities(
            supports_voice_cloning=True,
            supports_style_instructions=True,
            supports_speed_control=True,
            supports_multilingual=True,
            language_count=9,
            native_reaction_tags=("laughter", "breath"),
            supports_local_mlx=False,
            supports_local_audiocpp=False,
        ),
    ),
    "indextts-2.5": TTSModelSpec(
        id="indextts-2.5",
        name="IndexTTS 2.5 Studio",
        dataset_slug="novelova-indextts25",
        size_mb=5600,
        vram_mb=6500,
        description="Disentangled zero-shot voice cloning with per-line 8-vector emotional acting and pacing control.",
        wheels_needed=[
            "boto3",
            "soundfile",
            "transformers==4.52.1",
            "tokenizers==0.21.0",
            "accelerate==1.8.1",
            "descript-audiotools==0.7.2",
            "ffmpy",
            "g2p-en==2.1.0",
        ],
        capabilities=TTSModelCapabilities(
            supports_voice_cloning=True,
            supports_style_instructions=True,
            supports_speed_control=True,
            supports_multilingual=True,
            language_count=2,
            native_reaction_tags=(),
            supports_local_mlx=False,
            supports_local_audiocpp=False,
        ),
    ),
    "omnivoice": TTSModelSpec(
        id="omnivoice",
        name="OmniVoice Multilingual Studio",
        dataset_slug="novelova-omnivoice",
        size_mb=3200,
        vram_mb=5500,
        description="Opt-in 646-language zero-shot voice cloning and instruction-guided narration (k2-fsa/OmniVoice). Ideal for multilingual and non-English audiobooks.",
        is_default=False,
        wheels_needed=[
            "boto3",
            "soundfile",
            "omnivoice",
            "transformers",
            "accelerate",
        ],
        capabilities=TTSModelCapabilities(
            supports_voice_cloning=True,
            supports_style_instructions=True,
            supports_speed_control=True,
            supports_multilingual=True,
            language_count=646,
            native_reaction_tags=(),
            supports_local_mlx=False,
            supports_local_audiocpp=False,
        ),
    ),
}


def get_model_spec(model_id: str | None) -> TTSModelSpec:
    """Retrieve model specification by ID or default to Qwen3-TTS 1.7B Base."""
    if not model_id:
        return TTS_MODELS_CATALOG["qwen3-tts"]
    normalized = model_id.strip().lower()
    if normalized in ("qwen3-tts", "qwen3-tts-1.7b", "qwen3", "qwen-tts", "qwen"):
        return TTS_MODELS_CATALOG["qwen3-tts"]
    if normalized in ("omnivoice", "omni-voice", "k2-fsa/omnivoice"):
        return TTS_MODELS_CATALOG["omnivoice"]
    return TTS_MODELS_CATALOG.get(normalized, TTS_MODELS_CATALOG["qwen3-tts"])


def list_supported_models() -> list[TTSModelSpec]:
    """Return all supported TTS models."""
    return list(TTS_MODELS_CATALOG.values())


def check_engine_compatibility(
    model_id: str | None,
    *,
    require_cloning: bool = False,
    require_multilingual: bool = False,
    require_style_instructions: bool = False,
    require_local_mlx: bool = False,
) -> tuple[bool, list[str]]:
    """Validate whether a TTS engine meets the requested workflow capabilities."""
    spec = get_model_spec(model_id)
    caps = spec.capabilities
    reasons: list[str] = []
    if require_cloning and not caps.supports_voice_cloning:
        reasons.append(f"{spec.name} does not support zero-shot voice cloning.")
    if require_multilingual and not caps.supports_multilingual:
        reasons.append(f"{spec.name} is English-only and does not support multilingual synthesis.")
    if require_style_instructions and not caps.supports_style_instructions:
        reasons.append(f"{spec.name} does not support text style-instruction prompts.")
    if require_local_mlx and not caps.supports_local_mlx:
        reasons.append(f"{spec.name} is not supported on Apple Silicon mlx-audio.")
    return (len(reasons) == 0), reasons


def list_compatible_models(
    *,
    require_cloning: bool = False,
    require_multilingual: bool = False,
    require_style_instructions: bool = False,
    require_local_mlx: bool = False,
) -> list[TTSModelSpec]:
    """Return only TTS engines that satisfy all requested workflow constraints."""
    out: list[TTSModelSpec] = []
    for spec in TTS_MODELS_CATALOG.values():
        ok, _ = check_engine_compatibility(
            spec.id,
            require_cloning=require_cloning,
            require_multilingual=require_multilingual,
            require_style_instructions=require_style_instructions,
            require_local_mlx=require_local_mlx,
        )
        if ok:
            out.append(spec)
    return out


def normalize_text_for_engine(text: str, model_id: str | None) -> tuple[str, list[str]]:
    """Translate or strip bracketed reaction tags according to the target engine's capabilities.

    - Preserves inline SSML-lite prosody tags (`[pause ...]`, `[slow]`, `[fast]`,
      `[emphasis]`, `[spell]` and their closing tags).
    - Preserves native reaction tags supported by the target engine (e.g. `[laugh]`
      on `chatterbox-turbo`).
    - Extracts unsupported reaction/delivery tags (e.g. `[whisper]`, `[sigh]`) into
      `extracted_cues` and removes the raw bracket text so engines never speak markup aloud.
    """
    if not text:
        return "", []

    spec = get_model_spec(model_id)
    native = {t.lower() for t in spec.capabilities.native_reaction_tags}
    extracted_cues: list[str] = []

    def _handle_tag(m: re.Match[str]) -> str:
        inner = m.group(1).strip()
        lower = inner.lower()

        # Never strip SSML-lite prosody/pause tags
        if _SSML_PRESERVE_TAG_RE.match(inner):
            return m.group(0)

        # Keep native reaction tags supported by this specific engine
        if lower in native:
            return m.group(0)

        # Known delivery/reaction cue -> extract cleanly and strip bracket from spoken text
        if lower in _KNOWN_DELIVERY_CUES:
            if lower not in extracted_cues:
                extracted_cues.append(lower)
            return " "

        # LitRPG / novel bracketed terms (e.g. [Shadow Dance], [Fated], [Class: Terror])
        # MUST be spoken aloud rather than deleted (deleting them leaves empty quotes "" that
        # trigger neural TTS "WOOM/VHOOM" hallucinations). Unwrap the square brackets cleanly.
        return inner

    cleaned = _REACTION_TAG_RE.sub(_handle_tag, text)
    # Strip empty quote pairs (e.g. "" or “”) that could cause TTS audio hallucinations
    cleaned = re.sub(r'""|\'\'|“”|‘’', " ", cleaned)
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()
    cleaned = re.sub(r"\s+([,.;:!?])", r"\1", cleaned)
    return cleaned, extracted_cues
