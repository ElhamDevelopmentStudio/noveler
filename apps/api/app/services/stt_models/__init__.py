"""Registry of pluggable T4-safe Speech-to-Text (ASR) models."""

from __future__ import annotations

from typing import Any

from app.services.stt_models.base import SttAdapter, SttModelInfo
from app.services.stt_models.parakeet import ParakeetTdtSttAdapter
from app.services.stt_models.qwen3_asr import Qwen3AsrSttAdapter
from app.services.stt_models.whisper_turbo import WhisperTurboSttAdapter
from app.services.stt_models.whisperx import WhisperXDiarizeSttAdapter
from novelova_core.exceptions import ValidationError

DEFAULT_STT_MODEL_ID = "whisper-large-v3-turbo"

_ADAPTER_LIST: list[SttAdapter] = [
    WhisperTurboSttAdapter(),
    ParakeetTdtSttAdapter(),
    Qwen3AsrSttAdapter(),
    WhisperXDiarizeSttAdapter(),
]

STT_ADAPTERS: dict[str, SttAdapter] = {a.info.id: a for a in _ADAPTER_LIST}


def get_stt_adapter(model_id: str | None = None) -> SttAdapter:
    key = (model_id or DEFAULT_STT_MODEL_ID).strip()
    adapter = STT_ADAPTERS.get(key)
    if adapter is None:
        valid = ", ".join(STT_ADAPTERS.keys())
        raise ValidationError(f"Unknown STT model '{key}'. Available models: {valid}")
    return adapter


def list_stt_models() -> list[dict[str, Any]]:
    return [a.info.to_dict() for a in _ADAPTER_LIST]


__all__ = [
    "DEFAULT_STT_MODEL_ID",
    "STT_ADAPTERS",
    "SttAdapter",
    "SttModelInfo",
    "get_stt_adapter",
    "list_stt_models",
]
