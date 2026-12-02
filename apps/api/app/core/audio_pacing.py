"""Audio pacing defaults and deterministic pause-resolution helpers.

Centralizes Novelova's balanced inter-segment pause defaults, project-level
pacing multiplier scaling, and strict preservation of explicit 0ms overrides.
"""

from typing import Any

DEFAULT_AUDIO_PACING: dict[str, Any] = {
    "continuation_ms": 140,
    "same_speaker_ms": 240,
    "speaker_change_ms": 440,
    "scene_break_ms": 750,
    "chapter_title_ms": 900,
    "pacing_multiplier": 1.0,
}

MIN_PAUSE_MS = 0
MAX_PAUSE_MS = 5000
MIN_SEGMENT_OVERRIDE_MS = 0
MAX_SEGMENT_OVERRIDE_MS = 10000
MIN_PACING_MULTIPLIER = 0.5
MAX_PACING_MULTIPLIER = 2.0


def normalize_audio_pacing(raw: dict[str, Any] | None) -> dict[str, Any]:
    """Merge partial user/project pacing config with balanced defaults and clamp bounds."""
    src = raw if isinstance(raw, dict) else {}
    out: dict[str, Any] = {}
    for key in (
        "continuation_ms",
        "same_speaker_ms",
        "speaker_change_ms",
        "scene_break_ms",
        "chapter_title_ms",
    ):
        val = src.get(key)
        if val is None:
            out[key] = DEFAULT_AUDIO_PACING[key]
        else:
            out[key] = max(MIN_PAUSE_MS, min(MAX_PAUSE_MS, int(val)))

    mult_raw = src.get("pacing_multiplier")
    if mult_raw is None:
        out["pacing_multiplier"] = DEFAULT_AUDIO_PACING["pacing_multiplier"]
    else:
        out["pacing_multiplier"] = round(
            max(MIN_PACING_MULTIPLIER, min(MAX_PACING_MULTIPLIER, float(mult_raw))),
            2,
        )
    return out


def resolve_pause_after_ms(
    seg: dict[str, Any],
    next_seg: dict[str, Any] | None,
    pacing_cfg: dict[str, Any] | None = None,
) -> int:
    """Resolve silence duration (ms) to insert after `seg`.

    Rules:
    1. Explicit segment override (`pause_after_ms is not None`) is honored verbatim,
       including explicit `0` ms, and is NOT scaled by `pacing_multiplier`.
    2. Last segment in a chapter returns `0` (chapter lead-out silence handles tail).
    3. Otherwise, select the boundary default (chapter title, split-phrase
       continuation, scene break, same speaker, or speaker change) and scale by
       `pacing_multiplier`.
    """
    explicit = seg.get("pause_after_ms")
    if explicit is not None:
        return max(MIN_SEGMENT_OVERRIDE_MS, min(MAX_SEGMENT_OVERRIDE_MS, int(explicit)))

    if next_seg is None:
        return 0

    cfg = normalize_audio_pacing(pacing_cfg)
    mult = float(cfg["pacing_multiplier"])

    if seg.get("is_chapter_title"):
        base = int(cfg["chapter_title_ms"])
    elif (
        seg.get("continuation_type") == "starts_phrase"
        or next_seg.get("continuation_type") == "completes_phrase"
    ):
        base = int(cfg["continuation_ms"])
    elif seg.get("is_scene_break"):
        base = int(cfg["scene_break_ms"])
    else:
        cur_spk = (seg.get("speaker") or "Narrator").strip().lower()
        nxt_spk = (next_seg.get("speaker") or "Narrator").strip().lower()
        base = int(cfg["same_speaker_ms"]) if cur_spk == nxt_spk else int(cfg["speaker_change_ms"])

    return max(0, int(round(base * mult)))
