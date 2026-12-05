"""Registry of pluggable T4-safe Text-to-SFX models."""

from __future__ import annotations

from typing import Any

from app.services.sfx_design_models.audioldm2 import AudioLDM2SfxAdapter
from app.services.sfx_design_models.base import (
    SfxDesignAdapter,
    SfxModelInfo,
    apply_equal_power_loop_crossfade,
)
from app.services.sfx_design_models.moss_sfx import MOSSSoundEffectAdapter
from app.services.sfx_design_models.stable_audio import StableAudioOpenSfxAdapter
from app.services.sfx_design_models.tangoflux import TangoFluxSfxAdapter
from novelova_core.exceptions import ValidationError

DEFAULT_SFX_MODEL_ID = "tangoflux"

_ADAPTER_LIST: list[SfxDesignAdapter] = [
    TangoFluxSfxAdapter(),
    AudioLDM2SfxAdapter(),
    StableAudioOpenSfxAdapter(),
    MOSSSoundEffectAdapter(),
]

SFX_DESIGN_ADAPTERS: dict[str, SfxDesignAdapter] = {
    adapter.info.id: adapter for adapter in _ADAPTER_LIST
}

_HF_REPO_ALIAS: dict[str, SfxDesignAdapter] = {
    adapter.info.hf_repo: adapter for adapter in _ADAPTER_LIST
}


def get_sfx_design_adapter(model_id: str | None = None) -> SfxDesignAdapter:
    key = (model_id or DEFAULT_SFX_MODEL_ID).strip()
    adapter = SFX_DESIGN_ADAPTERS.get(key) or _HF_REPO_ALIAS.get(key)
    if adapter is None:
        valid = ", ".join(SFX_DESIGN_ADAPTERS.keys())
        raise ValidationError(f"Unknown SFX model '{key}'. Available models: {valid}")
    return adapter


def list_sfx_design_models() -> list[dict[str, Any]]:
    return [adapter.info.to_dict() for adapter in _ADAPTER_LIST]


__all__ = [
    "DEFAULT_SFX_MODEL_ID",
    "SFX_DESIGN_ADAPTERS",
    "SfxDesignAdapter",
    "SfxModelInfo",
    "apply_equal_power_loop_crossfade",
    "get_sfx_design_adapter",
    "list_sfx_design_models",
]
