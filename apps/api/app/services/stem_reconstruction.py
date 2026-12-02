"""Lossless float32 multi-track stem reconstruction and alignment verification.

Uses Python's C-backed `array('f')` (IEEE 754 32-bit float) with zero external
dependencies (no numpy required on the API server), separating pure linear stem
reconstruction from mastering:
- Accumulates takes in float32 headroom (never overwrites simultaneous takes,
  never applies destructive soft-limiting or hard clipping during reconstruction).
- Uses sample-exact `start_sample` coordinates when present (with graceful
  fallback to `round(start_ms * sample_rate / 1000)` for legacy alignments).
- Provides `verify_stems_sum_to_pre_master` for like-for-like automated
  regression verification against the pre-master mix.
"""

from __future__ import annotations

import math
import re
import struct
from array import array
from dataclasses import dataclass
from typing import Any, Sequence


@dataclass
class ReconstructedStem:
    track_index: int
    filename: str
    speaker: str
    stem_type: str  # "narrator" | "character" | "atmosphere"
    audio_f32: array  # array('f')
    take_count: int
    peak_linear: float


def sanitize_stem_slug(name: str) -> str:
    """Create a filesystem-safe lowercase slug for a speaker/stem filename."""
    clean = re.sub(r"[^a-zA-Z0-9]+", "_", (name or "unknown").strip()).strip("_").lower()
    return clean or "unknown"


def resolve_alignment_start_sample(
    entry: dict[str, Any],
    sample_rate: int,
) -> tuple[int, bool]:
    """Return `(start_sample, is_sample_exact)` for an alignment entry."""
    if entry.get("start_sample") is not None:
        return max(0, int(entry["start_sample"])), True
    start_ms = float(entry.get("start_ms", 0) or 0)
    return max(0, int(round(start_ms * sample_rate / 1000.0))), False


def pcm16_to_float32(pcm: bytes | bytearray | Sequence[int] | array) -> array:
    """Convert mono 16-bit signed PCM bytes/sequence to `array('f')` in [-1.0, 1.0]."""
    if isinstance(pcm, (bytes, bytearray)):
        i16 = array("h")
        i16.frombytes(pcm)
    elif isinstance(pcm, array) and pcm.typecode == "f":
        return array("f", pcm)
    elif isinstance(pcm, array) and pcm.typecode == "h":
        i16 = pcm
    else:
        i16 = array("h", pcm)
    inv = 1.0 / 32768.0
    return array("f", (s * inv for s in i16))


def encode_wav_float32_bytes(samples_f32: array, sample_rate: int) -> bytes:
    """Encode a mono `array('f')` into a standard 32-bit IEEE float WAV (format tag 3)."""
    num_samples = len(samples_f32)
    data_bytes = samples_f32.tobytes()
    data_size = len(data_bytes)
    channels = 1
    bits_per_sample = 32
    byte_rate = sample_rate * channels * (bits_per_sample // 8)
    block_align = channels * (bits_per_sample // 8)
    # RIFF + WAVE + fmt (18 bytes for IEEE float) + fact (4 bytes) + data
    riff_size = 4 + (8 + 18) + (8 + 4) + (8 + data_size)
    header = struct.pack(
        "<4sI4s4sIHHIIHH H 4sII 4sI",
        b"RIFF",
        riff_size,
        b"WAVE",
        b"fmt ",
        18,
        3,  # WAVE_FORMAT_IEEE_FLOAT
        channels,
        sample_rate,
        byte_rate,
        block_align,
        bits_per_sample,
        0,  # cbSize
        b"fact",
        4,
        num_samples,
        b"data",
        data_size,
    )
    return header + data_bytes


def reconstruct_stem_float32(
    takes: list[tuple[int, bytes | bytearray | Sequence[int] | array]],
    total_samples: int,
    gain: float = 1.0,
) -> tuple[array, float]:
    """Losslessly accumulate takes into a float32 `array('f')` with full dynamic headroom.

    Simultaneous or overlapping takes are summed additively (`+=`) without
    overwriting or nonlinear limiting/clipping.
    """
    n_total = max(0, int(total_samples))
    buf = array("f", [0.0]) * n_total
    if n_total <= 0 or not takes:
        return buf, 0.0

    g = float(gain)
    for start_s, raw_take in takes:
        take_f32 = pcm16_to_float32(raw_take)
        if start_s < 0:
            trim = -start_s
            if trim >= len(take_f32):
                continue
            take_f32 = take_f32[trim:]
            start_s = 0
        if start_s >= n_total or len(take_f32) == 0:
            continue

        copy_len = min(len(take_f32), n_total - start_s)
        if g == 1.0:
            for i in range(copy_len):
                buf[start_s + i] += take_f32[i]
        else:
            for i in range(copy_len):
                buf[start_s + i] += take_f32[i] * g

    peak = 0.0
    for val in buf:
        av = abs(val)
        if av > peak:
            peak = av
    return buf, peak


def reconstruct_atmosphere_stem_float32(
    atmosphere_spans: list[dict[str, Any]],
    atmosphere_pcm_by_key: dict[str, bytes | bytearray | Sequence[int] | array],
    sample_rate: int,
    total_samples: int,
) -> tuple[array, float, int]:
    """Reconstruct the separated atmosphere bed stem in float32 headroom."""
    n_total = max(0, int(total_samples))
    buf = array("f", [0.0]) * n_total
    if n_total <= 0 or not atmosphere_spans:
        return buf, 0.0, 0

    rendered_spans = 0
    for span in atmosphere_spans:
        atmo_id = span.get("atmosphere_id")
        name = (span.get("atmosphere_name") or "").strip()
        vol = float(span.get("volume", 0.15) or 0.15)

        raw = None
        if atmo_id and atmo_id in atmosphere_pcm_by_key:
            raw = atmosphere_pcm_by_key[atmo_id]
        elif name:
            clean_key = re.sub(r"[^a-zA-Z0-9]", "", name).lower()
            raw = atmosphere_pcm_by_key.get(clean_key) or atmosphere_pcm_by_key.get(name)

        if raw is None or len(raw) == 0:
            continue

        start_s, _ = resolve_alignment_start_sample(span, sample_rate)
        if start_s >= n_total:
            continue
        if span.get("end_sample") is not None:
            span_samples = max(1, int(span["end_sample"]) - start_s)
        else:
            d_ms = max(500.0, float(span.get("end_ms", 0) or 0) - float(span.get("start_ms", 0) or 0))
            span_samples = max(1, int(sample_rate * (d_ms / 1000.0)))

        raw_f32 = pcm16_to_float32(raw)
        raw_len = len(raw_f32)
        copy_len = min(span_samples, n_total - start_s)
        for i in range(copy_len):
            buf[start_s + i] += raw_f32[i % raw_len] * vol
        rendered_spans += 1

    peak = 0.0
    for val in buf:
        av = abs(val)
        if av > peak:
            peak = av
    return buf, peak, rendered_spans


def reconstruct_chapter_stems(
    *,
    alignments: list[dict[str, Any]],
    takes_by_segment_id: dict[str, bytes | bytearray | Sequence[int] | array],
    sample_rate: int,
    total_samples: int,
    atmosphere_spans: list[dict[str, Any]] | None = None,
    atmosphere_pcm_by_key: dict[str, bytes | bytearray | Sequence[int] | array] | None = None,
    speaker_gains: dict[str, float] | None = None,
) -> tuple[list[ReconstructedStem], dict[str, Any]]:
    """Reconstruct narrator, per-character, and optional atmosphere stems in float32."""
    gains = speaker_gains or {}
    speaker_takes: dict[str, list[tuple[int, Any]]] = {}
    speaker_order: list[str] = []
    all_sample_exact = bool(alignments)

    for entry in alignments:
        seg_id = str(entry.get("segment_id") or "")
        pcm = takes_by_segment_id.get(seg_id)
        if pcm is None:
            continue
        speaker = (entry.get("speaker") or "Narrator").strip() or "Narrator"
        start_s, is_exact = resolve_alignment_start_sample(entry, sample_rate)
        if not is_exact:
            all_sample_exact = False

        if speaker not in speaker_takes:
            speaker_takes[speaker] = []
            speaker_order.append(speaker)
        speaker_takes[speaker].append((start_s, pcm))

    # Always place Narrator first if present
    ordered_speakers: list[str] = []
    for spk in speaker_order:
        if spk.lower() == "narrator":
            ordered_speakers.insert(0, spk)
        else:
            ordered_speakers.append(spk)

    stems: list[ReconstructedStem] = []
    used_slugs: dict[str, int] = {}
    for idx, speaker in enumerate(ordered_speakers, start=1):
        base_slug = sanitize_stem_slug(speaker)
        count = used_slugs.get(base_slug, 0) + 1
        used_slugs[base_slug] = count
        slug = base_slug if count == 1 else f"{base_slug}_{count}"
        filename = f"{idx:02d}_{slug}.wav"
        gain = float(gains.get(speaker, 1.0))
        audio_f32, peak = reconstruct_stem_float32(speaker_takes[speaker], total_samples, gain=gain)
        stems.append(
            ReconstructedStem(
                track_index=idx,
                filename=filename,
                speaker=speaker,
                stem_type="narrator" if speaker.lower() == "narrator" else "character",
                audio_f32=audio_f32,
                take_count=len(speaker_takes[speaker]),
                peak_linear=round(peak, 6),
            )
        )

    has_atmo = False
    if atmosphere_spans and atmosphere_pcm_by_key:
        atmo_f32, atmo_peak, atmo_count = reconstruct_atmosphere_stem_float32(
            atmosphere_spans, atmosphere_pcm_by_key, sample_rate, total_samples
        )
        if atmo_count > 0:
            has_atmo = True
            stems.append(
                ReconstructedStem(
                    track_index=90,
                    filename="90_atmosphere.wav",
                    speaker="Atmosphere",
                    stem_type="atmosphere",
                    audio_f32=atmo_f32,
                    take_count=atmo_count,
                    peak_linear=round(atmo_peak, 6),
                )
            )

    manifest = {
        "sample_rate": sample_rate,
        "total_samples": total_samples,
        "wav_format": "PCM_FLOAT_32",
        "sample_exact_alignment": all_sample_exact,
        "inline_foley_baked_into_character_stems": True,
        "atmosphere_separated": has_atmo,
        "stems": [
            {
                "file": s.filename,
                "speaker": s.speaker,
                "type": s.stem_type,
                "takes": s.take_count,
                "peak_linear": s.peak_linear,
            }
            for s in stems
        ],
    }
    return stems, manifest


def verify_stems_sum_to_pre_master(
    stems: list[ReconstructedStem],
    pre_master_f32: array,
    tolerance: float = 1e-5,
) -> tuple[bool, float]:
    """Verify linear reconstruction invariant: sum(all_stems) == pre_master_f32."""
    n = len(pre_master_f32)
    summed = array("f", [0.0]) * n
    for stem in stems:
        m = min(n, len(stem.audio_f32))
        src = stem.audio_f32
        for i in range(m):
            summed[i] += src[i]

    max_err = 0.0
    for i in range(n):
        err = abs(summed[i] - pre_master_f32[i])
        if err > max_err:
            max_err = err
    return max_err <= tolerance, max_err
