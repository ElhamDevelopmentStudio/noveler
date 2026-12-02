"""Tests for Phase 2: Flexible Vocal-Only Rubric & Segment-Aware Text-Integrity Guard."""

from novelova_core.text_integrity import (
    sanitize_vocal_direction,
    strip_structured_attribution,
    verify_and_apply_segment_batch,
    verify_segment_text_integrity,
)


def test_catches_same_length_semantic_substitution():
    """Word-count ratio is 100%, yet meaning is inverted — must be caught."""
    res = verify_segment_text_integrity(
        original_text="I love you.",
        modified_text="I hate you.",
        segment_id="seg_1",
    )
    assert not res.passed
    assert len(res.violations) == 1
    v = res.violations[0]
    assert v.segment_id == "seg_1"
    assert v.op == "replace"
    assert v.original_span == "love"
    assert v.modified_span == "hate"


def test_catches_unauthorized_insertion_and_deletion():
    res_ins = verify_segment_text_integrity("Run!", "Run away now!", "seg_ins")
    assert not res_ins.passed
    assert res_ins.violations[0].op == "insert"

    res_del = verify_segment_text_integrity("Do not open the door.", "Open the door.", "seg_del")
    assert not res_del.passed
    assert res_del.violations[0].op == "delete"


def test_segment_boundary_isolation_and_partial_rollback():
    """Only the corrupted segment rolls back; intact sibling segments stay accepted."""
    originals = [
        {"id": "seg_1", "speaker": "Narrator", "text": "I saw him yesterday."},
        {"id": "seg_2", "speaker": "Narrator", "text": "He was carrying a bag."},
    ]
    candidates = [
        {"id": "seg_1", "speaker": "Narrator", "text": "I saw him yesterday."},
        {"id": "seg_2", "speaker": "Narrator", "text": "He was carrying a weapon."},
    ]
    resolved, report = verify_and_apply_segment_batch(originals, candidates)

    assert report["accepted_updates"] == 1
    assert report["rolled_back_count"] == 1
    assert report["rolled_back_segment_ids"] == ["seg_2"]
    assert resolved[0]["text"] == "I saw him yesterday."
    # seg_2 rolled back to original
    assert resolved[1]["text"] == "He was carrying a bag."


def test_structured_attribution_stripping_permitted_only_when_structured():
    """Structured dialogue-boundary attribution strip passes; loose deletion inside prose fails."""
    orig = '"Look closely," said Marcus.'
    stripped, removed = strip_structured_attribution(orig, canonical_speaker="Marcus")
    assert removed == ["said Marcus"]

    # Explicitly declared structured transform -> allowed
    ok = verify_segment_text_integrity(
        original_text=orig,
        modified_text=stripped,
        segment_id="seg_attr",
        applied_transforms=["strip_attribution"],
        canonical_speaker="Marcus",
    )
    assert ok.passed
    assert ok.applied_transform_verified == "strip_attribution"

    # Without explicit transform -> rejected
    denied_no_flag = verify_segment_text_integrity(
        original_text=orig,
        modified_text=stripped,
        segment_id="seg_attr",
        applied_transforms=None,
        canonical_speaker="Marcus",
    )
    assert not denied_no_flag.passed

    # Deleting "He said he" from inside non-boundary prose -> rejected even with flag!
    denied_non_boundary = verify_segment_text_integrity(
        original_text="He said he would never leave.",
        modified_text="Would never leave.",
        segment_id="seg_prose",
        applied_transforms=["strip_attribution"],
    )
    assert not denied_non_boundary.passed


def test_cjk_character_level_integrity():
    res = verify_segment_text_integrity("我爱你。", "我恨你。", "seg_cjk")
    assert not res.passed
    assert res.violations[0].original_span == "爱"
    assert res.violations[0].modified_span == "恨"


def test_sanitize_vocal_direction_flexible_acoustic_rubric():
    # Pure physical stage directions rejected
    assert sanitize_vocal_direction("He steps backward.") is None
    assert sanitize_vocal_direction("She looks away, arms folded.") is None
    assert sanitize_vocal_direction("Leaning forward slowly.") is None

    # Concise 1- or 2-dimension cues preserved (no forced 3-dim bloat)
    assert sanitize_vocal_direction("Dry, clipped.") == "Dry, clipped."
    assert sanitize_vocal_direction("Calm narration.") == "Calm narration."
    assert (
        sanitize_vocal_direction("Shocked, breathless, wavering voice.")
        == "Shocked, breathless, wavering voice."
    )

    # Cross-line relative references stripped cleanly
    assert sanitize_vocal_direction("Still crying, soft breathy voice.") == "soft breathy voice."
