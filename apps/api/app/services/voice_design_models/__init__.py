"""Registry of pluggable zero-reference Voice Design models (T4 16GB safe)."""

from __future__ import annotations

from typing import Any

from app.services.voice_design_models.base import VoiceDesignAdapter, VoiceDesignModelInfo
from app.services.voice_design_models.maya1 import Maya1VoiceDesignAdapter
from app.services.voice_design_models.moss_vg import MOSSVoiceGeneratorAdapter
from app.services.voice_design_models.omnivoice import OmniVoiceDesignAdapter
from app.services.voice_design_models.parler_tts import ParlerTTSLargeAdapter
from app.services.voice_design_models.qwen3 import Qwen3VoiceDesignAdapter
from app.services.voice_design_models.spark_tts import SparkTTSVoiceDesignAdapter
from app.services.voice_design_models.voicesculptor import VoiceSculptorVDAdapter
from app.services.voice_design_models.voxcpm2 import VoxCPM2VoiceDesignAdapter
from novelova_core.exceptions import ValidationError

DEFAULT_VOICE_DESIGN_MODEL_ID = "qwen3-voicedesign"

_ADAPTER_LIST: list[VoiceDesignAdapter] = [
    Qwen3VoiceDesignAdapter(),
    VoxCPM2VoiceDesignAdapter(),
    OmniVoiceDesignAdapter(),
    Maya1VoiceDesignAdapter(),
    ParlerTTSLargeAdapter(),
    MOSSVoiceGeneratorAdapter(),
    SparkTTSVoiceDesignAdapter(),
    VoiceSculptorVDAdapter(),
]

VOICE_DESIGN_ADAPTERS: dict[str, VoiceDesignAdapter] = {
    adapter.info.id: adapter for adapter in _ADAPTER_LIST
}

# Allow resolving by HF repo ID as well for backwards compatibility
_HF_REPO_ALIAS: dict[str, VoiceDesignAdapter] = {
    adapter.info.hf_repo: adapter for adapter in _ADAPTER_LIST
}


def get_voice_design_adapter(model_id: str | None = None) -> VoiceDesignAdapter:
    """Resolve a Voice Design model adapter by short id or HuggingFace repo id."""
    key = (model_id or DEFAULT_VOICE_DESIGN_MODEL_ID).strip()
    adapter = VOICE_DESIGN_ADAPTERS.get(key) or _HF_REPO_ALIAS.get(key)
    if adapter is None:
        valid = ", ".join(VOICE_DESIGN_ADAPTERS.keys())
        raise ValidationError(f"Unknown Voice Design model '{key}'. Available models: {valid}")
    return adapter


def list_voice_design_models() -> list[dict[str, Any]]:
    """Return serializable catalog of all registered Voice Design models."""
    return [adapter.info.to_dict() for adapter in _ADAPTER_LIST]


__all__ = [
    "DEFAULT_VOICE_DESIGN_MODEL_ID",
    "VOICE_DESIGN_ADAPTERS",
    "VoiceDesignAdapter",
    "VoiceDesignModelInfo",
    "get_voice_design_adapter",
    "list_voice_design_models",
]
