"""Tests for Phase 7 (Spec 5B): 10-Category 100-Line Benchmark, Quality Gate & Scorecard."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "experimental_qwen3"))

from eval_core import (
    BENCHMARK_CATEGORIES,
    CandidateMetrics,
    DatasetSampleQuality,
    build_100_line_benchmark,
    evaluate_candidate_against_baseline,
    filter_synthetic_dataset_samples,
    split_by_session,
)


def test_100_line_benchmark_covers_all_10_categories_evenly():
    lines = build_100_line_benchmark()
    assert len(lines) == 100
    assert len(BENCHMARK_CATEGORIES) == 10
    for cat in BENCHMARK_CATEGORIES:
        cat_lines = [ln for ln in lines if ln.category == cat]
        assert len(cat_lines) == 10
        assert all(ln.text.strip() and ln.vocal_direction.strip() for ln in cat_lines)
    short_lines = [ln for ln in lines if ln.is_short_utterance]
    assert len(short_lines) == 10


def test_dataset_quality_gate_rejects_drift_wer_clipping_and_silence():
    samples = [
        DatasetSampleQuality("good_1", "sess_a", 0.86, 0.02, 4.5, 0.85, -20.0),
        DatasetSampleQuality("bad_drift", "sess_a", 0.62, 0.01, 4.0, 0.80, -22.0),
        DatasetSampleQuality("bad_wer", "sess_b", 0.88, 0.25, 3.2, 0.78, -21.0),
        DatasetSampleQuality("bad_clip", "sess_b", 0.85, 0.02, 3.0, 0.995, -15.0),
        DatasetSampleQuality("bad_silent", "sess_c", 0.85, 0.00, 2.0, 0.01, -55.0),
        DatasetSampleQuality("bad_short", "sess_c", 0.85, 0.00, 0.2, 0.50, -24.0),
    ]
    accepted, rejected = filter_synthetic_dataset_samples(samples)
    assert [s.sample_id for s in accepted] == ["good_1"]
    assert len(rejected) == 5


def test_session_split_has_zero_leakage():
    samples = [
        DatasetSampleQuality(f"s_{sess}_{i}", f"session_{sess}", 0.85, 0.01, 3.0, 0.8, -20.0)
        for sess in range(10)
        for i in range(4)
    ]
    train, val = split_by_session(samples, val_fraction=0.2)
    train_sessions = {s.session_id for s in train}
    val_sessions = {s.session_id for s in val}
    assert len(train) > 0 and len(val) > 0
    assert train_sessions.isdisjoint(val_sessions)
    assert len(train) + len(val) == len(samples)


def test_individual_promotion_gates_prevent_identity_regression_masking():
    """High emotional expressiveness MUST NOT mask a speaker-identity regression."""
    baseline = CandidateMetrics(
        name="baseline_zero_shot",
        speaker_similarity=0.84,
        whisper_wer=0.03,
        short_utterance_eos_rate=1.0,
        prosody_separation_score=0.08,
        human_ab_win_rate=None,
        artifact_count=0,
        rtf=2.1,
        peak_vram_mb=5200.0,
    )

    # Expressive candidate that regressed on speaker identity -> MUST BE REJECTED
    bad_identity = CandidateMetrics(
        name="candidate_b_drifted",
        speaker_similarity=0.71,  # -0.13 regression!
        whisper_wer=0.025,
        short_utterance_eos_rate=1.0,
        prosody_separation_score=0.42,  # huge emotion gain
        human_ab_win_rate=0.75,
        artifact_count=0,
        rtf=2.0,
        peak_vram_mb=5500.0,
    )
    eval_bad = evaluate_candidate_against_baseline(baseline, bad_identity)
    assert eval_bad["promoted"] is False
    assert "speaker_similarity" in eval_bad["failed_gates"]

    # Strong candidate passing EVERY individual gate -> PROMOTED
    good_cand = CandidateMetrics(
        name="candidate_b_clean",
        speaker_similarity=0.83,  # within 0.02 of baseline
        whisper_wer=0.032,  # within 0.01 of baseline
        short_utterance_eos_rate=1.0,
        prosody_separation_score=0.28,  # +0.20 gain
        human_ab_win_rate=0.68,
        artifact_count=0,
        rtf=1.9,
        peak_vram_mb=5600.0,
    )
    eval_good = evaluate_candidate_against_baseline(baseline, good_cand)
    assert eval_good["promoted"] is True
    assert eval_good["failed_gates"] == []
