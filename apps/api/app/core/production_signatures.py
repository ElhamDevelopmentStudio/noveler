"""Two-layer production staleness signatures and unified chapter status helpers.

Separates:
1. Speech Take Staleness (`source_signature_sha256` on `SegmentTakeModel`):
   Depends ONLY on inputs that affect the spoken vocal waveform (normalized spoken
   text, voice assignment, voice reference digest, TTS model/version, emotion/delivery
   direction, and speech inference settings).
2. Final Mix / Master Staleness (`mix_signature_sha256` on `ChapterModel`):
   Depends on assembled mix inputs (active take IDs, segment pauses/pacing, Foley
   cues, background atmosphere/music, voice filters, and mastering settings).

Legacy takes without a stored `source_signature_sha256` are explicitly labelled
`"unverified"` rather than silently treated as `"current"`.
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Literal

from app.core.audio_pacing import normalize_audio_pacing
from app.services.audio_effects import clean_text_for_foley_replacement

SegmentFreshness = Literal["current", "stale", "unverified", "missing"]


def _canonical_json(data: Any) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def _sha256_json(data: Any) -> str:
    return hashlib.sha256(_canonical_json(data).encode("utf-8")).hexdigest()


def normalize_spoken_text_for_signature(
    text: str | None,
    sfx_cues: list[dict[str, Any]] | None = None,
) -> str:
    """Normalize whitespace and strip Foley-replaced words so cosmetic spacing doesn't cause false staleness."""
    raw = clean_text_for_foley_replacement(text or "", sfx_cues) if sfx_cues else (text or "")
    return re.sub(r"\s+", " ", raw).strip()


def compute_voice_reference_digest(
    audio_storage_key: str | None,
    updated_at: Any | None = None,
) -> str | None:
    """Deterministic digest matching ChapterService's voice reference fingerprint."""
    if not audio_storage_key:
        return None
    ts = (
        updated_at.isoformat()
        if hasattr(updated_at, "isoformat")
        else (str(updated_at) if updated_at else "")
    )
    return hashlib.sha256(f"{audio_storage_key}|{ts}".encode()).hexdigest()


def compute_speech_source_signature(
    *,
    text: str | None,
    sfx_cues: list[dict[str, Any]] | None = None,
    voice_id: str | None = None,
    voice_audio_sha256: str | None = None,
    tts_model: str | None = None,
    tts_model_version: str | None = None,
    emotion: str | None = None,
    emotion_profile: dict[str, Any] | None = None,
    delivery_type: str | None = "narration",
    speed: float | None = None,
    instruction_text: str | None = None,
) -> tuple[str, dict[str, Any]]:
    """Compute `(sha256_hex, snapshot_dict)` for speech take staleness."""
    normalized_text = normalize_spoken_text_for_signature(text, sfx_cues)
    normalized_model = (tts_model or "qwen3-tts").strip().lower()
    normalized_emotion = (emotion or "").strip().lower() or None
    normalized_delivery = (delivery_type or "narration").strip().lower()
    normalized_instruction = (instruction_text or "").strip() or None
    normalized_speed = round(float(speed), 3) if speed is not None else None

    snapshot: dict[str, Any] = {
        "v": 1,
        "text_sha256": hashlib.sha256(normalized_text.encode("utf-8")).hexdigest(),
        "voice_id": voice_id or None,
        "voice_audio_sha256": voice_audio_sha256 or None,
        "tts_model": normalized_model,
        "tts_model_version": (tts_model_version or "").strip() or None,
        "emotion": normalized_emotion,
        "emotion_profile_sha256": _sha256_json(emotion_profile) if emotion_profile else None,
        "delivery_type": normalized_delivery,
        "instruction_text": normalized_instruction,
        "speed": normalized_speed,
    }
    return _sha256_json(snapshot), snapshot


def diff_speech_signature_snapshots(
    take_snapshot: dict[str, Any] | None,
    live_snapshot: dict[str, Any],
) -> list[str]:
    """Return human-readable reasons explaining why a speech take is stale."""
    if not take_snapshot or not isinstance(take_snapshot, dict):
        return ["Speech inputs changed since take was generated"]

    reasons: list[str] = []
    if take_snapshot.get("text_sha256") != live_snapshot.get("text_sha256"):
        reasons.append("Spoken text changed")
    if take_snapshot.get("voice_id") != live_snapshot.get("voice_id"):
        reasons.append("Character voice changed")
    elif take_snapshot.get("voice_audio_sha256") != live_snapshot.get("voice_audio_sha256"):
        reasons.append("Voice reference audio updated")
    if take_snapshot.get("tts_model") != live_snapshot.get("tts_model") or take_snapshot.get(
        "tts_model_version"
    ) != live_snapshot.get("tts_model_version"):
        reasons.append("TTS model or version changed")
    if (
        take_snapshot.get("emotion") != live_snapshot.get("emotion")
        or take_snapshot.get("emotion_profile_sha256")
        != live_snapshot.get("emotion_profile_sha256")
        or take_snapshot.get("delivery_type") != live_snapshot.get("delivery_type")
        or take_snapshot.get("instruction_text") != live_snapshot.get("instruction_text")
    ):
        reasons.append("Emotion or delivery direction changed")
    if take_snapshot.get("speed") != live_snapshot.get("speed"):
        reasons.append("Inference speed changed")

    return reasons or ["Speech inputs changed since take was generated"]


def resolve_segment_freshness(
    *,
    has_audio: bool,
    take_signature: str | None,
    take_snapshot: dict[str, Any] | None,
    live_signature: str,
    live_snapshot: dict[str, Any],
) -> tuple[SegmentFreshness, list[str]]:
    """Determine `(freshness, stale_reasons)` for a segment's speech take."""
    if not has_audio:
        return "missing", []
    if not take_signature:
        return "unverified", ["Legacy take without source signature"]
    if take_signature != live_signature:
        return "stale", diff_speech_signature_snapshots(take_snapshot, live_snapshot)
    return "current", []


def compute_chapter_mix_signature(
    *,
    segments: list[Any],
    pacing_cfg: dict[str, Any] | None = None,
    mastering_cfg: dict[str, Any] | None = None,
) -> tuple[str, dict[str, Any]]:
    """Compute `(sha256_hex, snapshot_dict)` for final chapter mix/master staleness."""
    sorted_segs = sorted(segments, key=lambda s: getattr(s, "order_index", 0))
    normalized_pacing = normalize_audio_pacing(pacing_cfg)

    takes_payload = [
        {
            "segment_id": s.id,
            "active_take_id": getattr(s, "active_take_id", None),
            "audio_url": getattr(s, "audio_url", None)
            if not getattr(s, "active_take_id", None)
            else None,
            "duration_ms": getattr(s, "duration_ms", None),
        }
        for s in sorted_segs
    ]
    pacing_payload = {
        "pacing_cfg": normalized_pacing,
        "segment_pauses": [
            {"segment_id": s.id, "pause_after_ms": getattr(s, "pause_after_ms", None)}
            for s in sorted_segs
        ],
    }
    foley_payload = [
        {"segment_id": s.id, "sfx_cues": getattr(s, "sfx_cues", None) or []} for s in sorted_segs
    ]
    atmosphere_payload = [
        {
            "segment_id": s.id,
            "atmosphere_id": getattr(s, "atmosphere_id", None),
            "atmosphere_volume": getattr(s, "atmosphere_volume", None),
        }
        for s in sorted_segs
    ]
    filters_payload = [
        {"segment_id": s.id, "voice_filter_id": getattr(s, "voice_filter_id", None)}
        for s in sorted_segs
    ]

    snapshot: dict[str, Any] = {
        "v": 1,
        "takes_sha256": _sha256_json(takes_payload),
        "pacing_sha256": _sha256_json(pacing_payload),
        "foley_sha256": _sha256_json(foley_payload),
        "atmosphere_sha256": _sha256_json(atmosphere_payload),
        "filters_sha256": _sha256_json(filters_payload),
        "mastering_sha256": _sha256_json(mastering_cfg) if mastering_cfg else None,
    }
    return _sha256_json(snapshot), snapshot


def diff_mix_signature_snapshots(
    stored_snapshot: dict[str, Any] | None,
    live_snapshot: dict[str, Any],
) -> list[str]:
    """Return human-readable reasons explaining why the chapter final mix is out of date."""
    if not stored_snapshot or not isinstance(stored_snapshot, dict):
        return ["Mix inputs changed since master was built"]

    reasons: list[str] = []
    if stored_snapshot.get("takes_sha256") != live_snapshot.get("takes_sha256"):
        reasons.append("Speech takes updated")
    if stored_snapshot.get("pacing_sha256") != live_snapshot.get("pacing_sha256"):
        reasons.append("Segment timing or pauses changed")
    if stored_snapshot.get("foley_sha256") != live_snapshot.get("foley_sha256"):
        reasons.append("Foley cues changed")
    if stored_snapshot.get("atmosphere_sha256") != live_snapshot.get("atmosphere_sha256"):
        reasons.append("Background atmosphere changed")
    if stored_snapshot.get("filters_sha256") != live_snapshot.get("filters_sha256"):
        reasons.append("Voice filters changed")
    if stored_snapshot.get("mastering_sha256") != live_snapshot.get("mastering_sha256"):
        reasons.append("Mastering settings changed")

    return reasons or ["Mix inputs changed since master was built"]


def build_chapter_production_status(
    *,
    chapter_audio_url: str | None,
    chapter_audio_job_status: str | None,
    stored_mix_signature: str | None,
    stored_mix_snapshot: dict[str, Any] | None,
    live_mix_signature: str,
    live_mix_snapshot: dict[str, Any],
    freshness_counts: dict[str, int],
) -> dict[str, Any]:
    """Build the unified chapter production status summary."""
    total = sum(freshness_counts.values())
    current_count = freshness_counts.get("current", 0)
    stale_count = freshness_counts.get("stale", 0)
    unverified_count = freshness_counts.get("unverified", 0)
    missing_count = freshness_counts.get("missing", 0)

    is_generating = chapter_audio_job_status == "generating"
    is_failed = chapter_audio_job_status == "failed"
    has_master = bool(chapter_audio_url and chapter_audio_url.strip())

    # 1. Speech generation stage
    if is_generating:
        speech_state = "generating"
    elif total == 0:
        speech_state = "empty"
    elif missing_count == total:
        speech_state = "not_started"
    elif missing_count > 0 or stale_count > 0:
        speech_state = "needs_attention"
    elif unverified_count > 0:
        speech_state = "unverified"
    else:
        speech_state = "complete"

    # 2. Mix & Final Master stage
    mix_reasons: list[str] = []
    if is_generating:
        mix_state = "generating"
        master_state = "generating"
    elif not has_master:
        mix_state = "not_built"
        master_state = "missing"
    elif not stored_mix_signature:
        mix_state = "unverified"
        master_state = "unverified"
        mix_reasons = ["Legacy master without mix signature"]
    elif stored_mix_signature != live_mix_signature:
        mix_state = "out_of_date"
        master_state = "needs_rebuild"
        mix_reasons = diff_mix_signature_snapshots(stored_mix_snapshot, live_mix_snapshot)
    else:
        mix_state = "up_to_date"
        master_state = "current"

    # 3. Overall status & single recommended primary action
    if is_generating:
        overall_state = "generating"
        recommended_action = "none"
    elif is_failed:
        overall_state = "failed"
        recommended_action = (
            "generate_missing_and_stale" if (missing_count + stale_count) > 0 else "generate_all"
        )
    elif total == 0:
        overall_state = "empty"
        recommended_action = "none"
    elif missing_count == total:
        overall_state = "needs_audio"
        recommended_action = "generate_all"
    elif missing_count > 0 or stale_count > 0:
        overall_state = "needs_audio"
        recommended_action = "generate_missing_and_stale"
    elif master_state in ("needs_rebuild", "missing"):
        overall_state = "needs_rebuild"
        recommended_action = "rebuild_master"
    elif unverified_count > 0 or master_state == "unverified":
        overall_state = "unverified"
        recommended_action = "verify_legacy"
    else:
        overall_state = "ready"
        recommended_action = "none"

    return {
        "overall_state": overall_state,
        "recommended_action": recommended_action,
        "speech": {
            "state": speech_state,
            "total_segments": total,
            "current_count": current_count,
            "stale_count": stale_count,
            "unverified_count": unverified_count,
            "missing_count": missing_count,
        },
        "speech_qa": {
            "state": "not_run",
            "issues_count": 0,
        },
        "waveform_edits": {
            "state": "none",
            "edited_takes_count": 0,
        },
        "foley_and_mixing": {
            "state": mix_state,
            "reasons": mix_reasons,
        },
        "final_master": {
            "state": master_state,
            "has_audio": has_master,
            "reasons": mix_reasons,
        },
    }
