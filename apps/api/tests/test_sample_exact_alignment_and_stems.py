"""Phase 3 Regression Suite: Sample-Exact Alignment & Lossless Float32 Stem Reconstruction."""

import math
from array import array

from app.services.stem_reconstruction import (
    encode_wav_float32_bytes,
    pcm16_to_float32,
    reconstruct_chapter_stems,
    reconstruct_stem_float32,
    verify_stems_sum_to_pre_master,
)


def _sine_pcm16(
    freq_hz: float, num_samples: int, sample_rate: int = 24000, amp: float = 0.5
) -> array:
    two_pi_f = 2.0 * math.pi * freq_hz / float(sample_rate)
    scale = amp * 32767.0
    return array("h", (int(math.sin(two_pi_f * i) * scale) for i in range(num_samples)))


def test_zero_cumulative_drift_across_300_fractional_ms_segments():
    """Verify 300 segments with fractional-ms sample lengths reconstruct with 0-sample drift."""
    sr = 24000
    lead_in_samples = 2400  # 100ms
    pause_samples = 576  # 24ms
    # 241 samples = 10.0416ms (non-integer ms that would accumulate drift under int(dur_ms)!)
    seg_samples = 241

    master_i16 = array("h", [0]) * lead_in_samples
    alignments: list[dict] = []
    takes_by_id: dict[str, array] = {}
    cursor = lead_in_samples

    speakers = ["Narrator", "Elena", "Marcus"]
    for i in range(300):
        seg_id = f"seg_{i}"
        spk = speakers[i % 3]
        pcm = _sine_pcm16(220.0 + (i % 5) * 40.0, seg_samples, sr, amp=0.35)
        start_s = cursor
        end_s = start_s + seg_samples
        master_i16.extend(pcm)
        cursor = end_s

        alignments.append(
            {
                "segment_id": seg_id,
                "order_index": i,
                "speaker": spk,
                "is_chapter_title": i == 0,
                "start_ms": int(round((start_s / float(sr)) * 1000.0)),
                "end_ms": int(round((end_s / float(sr)) * 1000.0)),
                "duration_ms": int(round((seg_samples / float(sr)) * 1000.0)),
                "start_sample": start_s,
                "end_sample": end_s,
                "num_samples": seg_samples,
                "sample_rate": sr,
            }
        )
        takes_by_id[seg_id] = pcm

        if i < 299:
            master_i16.extend(array("h", [0]) * pause_samples)
            cursor += pause_samples

    lead_out_samples = 4800
    master_i16.extend(array("h", [0]) * lead_out_samples)
    total_samples = cursor + lead_out_samples
    assert len(master_i16) == total_samples
    pre_master_f32 = pcm16_to_float32(master_i16)

    stems, manifest = reconstruct_chapter_stems(
        alignments=alignments,
        takes_by_segment_id=takes_by_id,
        sample_rate=sr,
        total_samples=total_samples,
    )

    assert manifest["sample_exact_alignment"] is True
    assert manifest["wav_format"] == "PCM_FLOAT_32"
    assert len(stems) == 3
    assert stems[0].speaker == "Narrator"

    ok, max_err = verify_stems_sum_to_pre_master(stems, pre_master_f32, tolerance=1e-5)
    assert ok, f"Sum-to-pre-master error {max_err} exceeded tolerance"


def test_overlapping_takes_preserve_float32_headroom_without_overwrite_or_clipping():
    """Simultaneous takes from the same speaker sum additively in float32 (>1.0 headroom preserved)."""
    take_a = array("h", [int(0.8 * 32767)]) * 1000
    take_b = array("h", [int(0.7 * 32767)]) * 1000

    # Overlap takes at samples [500..1000)
    stem_f32, peak = reconstruct_stem_float32([(0, take_a), (500, take_b)], total_samples=2000)

    # Non-overlapping leading region == take_a (~0.8)
    assert abs(stem_f32[100] - 0.8) < 1e-3
    # Overlapping region == take_a + take_b (~1.5), NOT overwritten (0.7) and NOT clipped (1.0)!
    assert abs(stem_f32[750] - 1.5) < 1e-3
    assert peak > 1.49
    # Non-overlapping trailing region == take_b (~0.7)
    assert abs(stem_f32[1200] - 0.7) < 1e-3

    # Verify IEEE 32-bit float WAV encoding header
    wav_bytes = encode_wav_float32_bytes(stem_f32, 24000)
    assert wav_bytes[:4] == b"RIFF"
    assert wav_bytes[8:12] == b"WAVE"
    assert len(wav_bytes) > 2000 * 4


def test_stems_plus_separated_atmosphere_sum_to_pre_master():
    """Narrator + character + 1-line cameo + atmosphere stem sum identically to pre-master float32 mix."""
    sr = 8000
    total_samples = sr * 4  # 4.0s
    t_title = _sine_pcm16(300.0, sr // 2, sr, amp=0.4)
    t_elena = _sine_pcm16(440.0, sr, sr, amp=0.4)
    t_cameo = _sine_pcm16(520.0, sr // 2, sr, amp=0.35)
    atmo_loop = _sine_pcm16(90.0, sr // 4, sr, amp=0.5)

    alignments = [
        {
            "segment_id": "__title",
            "order_index": -1,
            "speaker": "Narrator",
            "is_chapter_title": True,
            "start_sample": 0,
            "end_sample": sr // 2,
        },
        {
            "segment_id": "s1",
            "order_index": 0,
            "speaker": "Elena",
            "start_sample": sr,
            "end_sample": 2 * sr,
        },
        {
            "segment_id": "s2",
            "order_index": 1,
            "speaker": "Guard Cameo",
            "start_sample": int(2.5 * sr),
            "end_sample": 3 * sr,
        },
    ]
    atmo_spans = [
        {
            "atmosphere_id": "rain_1",
            "atmosphere_name": "Rain",
            "volume": 0.2,
            "start_sample": sr,
            "end_sample": 3 * sr,
        },
    ]

    # Build exact pre-master float32 reference
    pre_master_f32 = array("f", [0.0]) * total_samples
    for idx_s, val in enumerate(pcm16_to_float32(t_title)):
        pre_master_f32[idx_s] += val
    for idx_s, val in enumerate(pcm16_to_float32(t_elena)):
        pre_master_f32[sr + idx_s] += val
    for idx_s, val in enumerate(pcm16_to_float32(t_cameo)):
        pre_master_f32[int(2.5 * sr) + idx_s] += val
    atmo_f32 = pcm16_to_float32(atmo_loop)
    for idx_s in range(2 * sr):
        pre_master_f32[sr + idx_s] += atmo_f32[idx_s % len(atmo_f32)] * 0.2

    stems, manifest = reconstruct_chapter_stems(
        alignments=alignments,
        takes_by_segment_id={"__title": t_title, "s1": t_elena, "s2": t_cameo},
        sample_rate=sr,
        total_samples=total_samples,
        atmosphere_spans=atmo_spans,
        atmosphere_pcm_by_key={"rain_1": atmo_loop},
    )

    assert manifest["atmosphere_separated"] is True
    assert manifest["inline_foley_baked_into_character_stems"] is True
    assert [s.speaker for s in stems] == ["Narrator", "Elena", "Guard Cameo", "Atmosphere"]

    ok, max_err = verify_stems_sum_to_pre_master(stems, pre_master_f32, tolerance=1e-5)
    assert ok, f"Sum-to-pre-master with atmosphere failed: max_err={max_err}"
