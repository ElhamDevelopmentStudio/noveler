"""Segment-aware text-integrity verification and vocal-only acoustic rubric sanitization.

Complexity note:
    `difflib.SequenceMatcher` has O(N * M) worst-case quadratic time complexity.
    Because verification runs strictly per-segment (typically 10-120 tokens) rather
    than across an entire chapter, runtime stays sub-millisecond per segment while
    preserving exact segment boundaries and violation positions.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Any

from novelova_core.linguistics import SPEECH_VERBS

# Tokenizes Latin/apostrophe words AND individual CJK / Hangul characters
_TOKEN_RE = re.compile(
    r"[a-z0-9]+(?:'[a-z0-9]+)?|[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]",
    re.IGNORECASE,
)

# Relative cross-line references that fail when TTS synthesizes each line in isolation
_RELATIVE_CUE_RE = re.compile(
    r"\b(?:still\s+(?:crying|angry|whispering|shouting|sobbing|laughing|furious|calm|sad|scared)|"
    r"same\s+(?:tone|voice|delivery|energy)|continuing\s+(?:to|from)|as\s+before)\b",
    re.IGNORECASE,
)

# Purely physical / visual stage-direction verbs that TTS cannot render acoustically
_PHYSICAL_ACTION_RE = re.compile(
    r"\b(?:steps?\s+back(?:ward)?|steps?\s+forward|looks?\s+away|glanc(?:es?|ing)\s+(?:away|around|down|up)|"
    r"turns?\s+away|nods?\s+(?:slowly|once|faintly)?|shakes?\s+(?:his|her|their)\s+head|"
    r"cross(?:es|ing)\s+(?:his|her|their)\s+arms|arms?\s+folded|lean(?:s|ing)?\s+(?:forward|back)|"
    r"frown(?:s|ing)|narrow(?:s|ing)\s+(?:his|her|their)\s+eyes|walks?\s+(?:away|over)|"
    r"stands?\s+up|sits?\s+down|points?\s+at)\b",
    re.IGNORECASE,
)

# Recognized acoustic cues (emotion/tone, delivery/pace, vocal quality)
_ACOUSTIC_CUE_RE = re.compile(
    r"\b(?:voice|tone|delivery|narration|whisper(?:ed|ing)?|hushed|clipped|measured|urgent|"
    r"raspy|gravelly|breathy|breathless|wavering|cracking|tight|soft|warm|cold|dry|wry|"
    r"calm|somber|tense|furious|angry|sad|fearful|shocked|triumphant|tender|bitter|flat|"
    r"guarded|firm|quiet|loud|shouted|snapped|halting|rushed|slow|steady|bright|dark|heavy|"
    r"amused|sarcastic|pleading|desperate|resigned|exhausted|excited|cheerful|melancholic)\b",
    re.IGNORECASE,
)

_PRONOUN_SUBJECT_RE = r"(?:he|she|they|i|we)"


@dataclass(frozen=True)
class TextIntegrityViolation:
    segment_id: str
    op: str  # "replace" | "delete" | "insert"
    orig_offset: int
    original_span: str
    modified_span: str


@dataclass
class SegmentIntegrityResult:
    segment_id: str
    passed: bool
    violations: list[TextIntegrityViolation] = field(default_factory=list)
    applied_transform_verified: str | None = None


def tokenize_for_integrity(text: str) -> list[str]:
    """Normalize and tokenize text into lowercase words / CJK characters."""
    if not text:
        return []
    # Normalize smart apostrophes and strip hyphen joins cleanly
    normalized = text.replace("’", "'").replace("‘", "'")
    return [m.group(0).lower() for m in _TOKEN_RE.finditer(normalized)]


def sanitize_vocal_direction(direction: str | None, max_chars: int = 160) -> str | None:
    """Validate and clean a flexible acoustic direction string.

    - Preserves concise 1- or 2-dimension cues (does NOT require all 3 dimensions).
    - Rejects purely physical/visual stage directions that lack acoustic guidance.
    - Strips unsupported cross-line relative references.
    """
    if not direction or not isinstance(direction, str):
        return None
    cleaned = re.sub(r"\s+", " ", direction).strip()
    if not cleaned:
        return None

    # Remove relative cross-line phrases
    cleaned = _RELATIVE_CUE_RE.sub("", cleaned)
    cleaned = re.sub(r"\s*,\s*,+", ", ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ,;-")
    if not cleaned:
        return None

    # If the cue describes physical body language with no acoustic terms, reject it
    if _PHYSICAL_ACTION_RE.search(cleaned) and not _ACOUSTIC_CUE_RE.search(cleaned):
        return None

    return cleaned[:max_chars].strip() or None


def strip_structured_attribution(
    text: str,
    canonical_speaker: str | None = None,
    speaker_aliases: list[str] | None = None,
) -> tuple[str, list[str]]:
    """Deterministically strip explicit dialogue-boundary attribution tags outside quotes.

    Matches strict structured patterns like:
      - `, said he.` / `, he said.`
      - `, asked Marcus,` / `, Elena replied.`
    Returns `(stripped_text, removed_clauses)`.
    """
    if not text:
        return text, []

    subject_parts = [_PRONOUN_SUBJECT_RE]
    names: list[str] = []
    if canonical_speaker:
        names.append(canonical_speaker.strip())
    if speaker_aliases:
        names.extend(a.strip() for a in speaker_aliases if a and a.strip())
    for n in sorted(set(names), key=len, reverse=True):
        if n:
            subject_parts.append(re.escape(n))
    subject_pattern = "(?:" + "|".join(subject_parts) + ")"

    # Attribution clause: (verb subject) or (subject verb), anchored by comma/quote/boundary
    attr_re = re.compile(
        rf"""
        (?:,\s*|(?<=["”])\s+)
        (?:
            (?:{SPEECH_VERBS})\s+{subject_pattern}
            |
            {subject_pattern}\s+(?:{SPEECH_VERBS})
        )
        (?=\s*(?:[,.;:!?]|["”]|$))
        """,
        re.IGNORECASE | re.VERBOSE,
    )

    removed: list[str] = []

    def _repl(match: re.Match[str]) -> str:
        removed.append(match.group(0).strip())
        return ""

    stripped = attr_re.sub(_repl, text)
    stripped = re.sub(r"\s+([,.;:!?])", r"\1", stripped)
    stripped = re.sub(r"\s{2,}", " ", stripped).strip()
    return stripped, removed


def verify_segment_text_integrity(
    original_text: str,
    modified_text: str,
    segment_id: str,
    *,
    applied_transforms: list[str] | None = None,
    canonical_speaker: str | None = None,
    speaker_aliases: list[str] | None = None,
) -> SegmentIntegrityResult:
    """Verify that `modified_text` preserves `original_text` at the token-sequence level.

    Unauthorized insertions, deletions, and substitutions (including same-length
    semantic swaps like "I love you." -> "I hate you.") are always rejected.
    Explicitly declared structured transformations (e.g., `strip_attribution`)
    are validated against deterministic transformation rules rather than loose
    token allowlists.
    """
    transforms = set(applied_transforms or [])
    baseline_text = original_text
    verified_transform: str | None = None

    if "strip_attribution" in transforms:
        stripped, removed = strip_structured_attribution(
            original_text,
            canonical_speaker=canonical_speaker,
            speaker_aliases=speaker_aliases,
        )
        if removed:
            baseline_text = stripped
            verified_transform = "strip_attribution"

    orig_toks = tokenize_for_integrity(baseline_text)
    mod_toks = tokenize_for_integrity(modified_text)

    if orig_toks == mod_toks:
        return SegmentIntegrityResult(
            segment_id=segment_id,
            passed=True,
            violations=[],
            applied_transform_verified=verified_transform,
        )

    matcher = SequenceMatcher(None, orig_toks, mod_toks, autojunk=False)
    violations: list[TextIntegrityViolation] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        violations.append(
            TextIntegrityViolation(
                segment_id=segment_id,
                op=tag,
                orig_offset=i1,
                original_span=" ".join(orig_toks[i1:i2]),
                modified_span=" ".join(mod_toks[j1:j2]),
            )
        )

    return SegmentIntegrityResult(
        segment_id=segment_id,
        passed=len(violations) == 0,
        violations=violations,
        applied_transform_verified=verified_transform if not violations else None,
    )


def verify_and_apply_segment_batch(
    original_segments: list[dict[str, Any]],
    candidate_updates: list[dict[str, Any]],
    *,
    speaker_aliases_by_name: dict[str, list[str]] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Validate candidate segment updates per segment_id and roll back any unauthorized edits.

    Each item in `original_segments` must have `{"id": str, "text": str, ...}`.
    Each item in `candidate_updates` must have `{"id": str, "text": str, ...}`
    (optionally `applied_transforms: list[str]`).

    Returns `(resolved_segments, audit_report)` where any segment failing integrity
    retains its untouched original text.
    """
    alias_map = speaker_aliases_by_name or {}
    updates_by_id = {str(u["id"]): u for u in candidate_updates if "id" in u}

    resolved: list[dict[str, Any]] = []
    rolled_back_ids: list[str] = []
    all_violations: list[dict[str, Any]] = []
    accepted_count = 0

    for orig in original_segments:
        seg_id = str(orig["id"])
        cand = updates_by_id.get(seg_id)
        if cand is None or cand.get("text") is None:
            resolved.append(dict(orig))
            continue

        speaker = cand.get("speaker") or orig.get("speaker")
        aliases = alias_map.get(speaker, []) if speaker else []
        res = verify_segment_text_integrity(
            original_text=str(orig.get("text") or ""),
            modified_text=str(cand.get("text") or ""),
            segment_id=seg_id,
            applied_transforms=cand.get("applied_transforms"),
            canonical_speaker=speaker,
            speaker_aliases=aliases,
        )
        if res.passed:
            merged = dict(orig)
            merged.update({k: v for k, v in cand.items() if k != "applied_transforms"})
            resolved.append(merged)
            accepted_count += 1
        else:
            # Automatic rollback: keep original text untouched, log exact violations
            rolled_back_ids.append(seg_id)
            for v in res.violations:
                all_violations.append(
                    {
                        "segment_id": v.segment_id,
                        "op": v.op,
                        "orig_offset": v.orig_offset,
                        "original_span": v.original_span,
                        "modified_span": v.modified_span,
                    }
                )
            resolved.append(dict(orig))

    report = {
        "total_segments": len(original_segments),
        "accepted_updates": accepted_count,
        "rolled_back_count": len(rolled_back_ids),
        "rolled_back_segment_ids": rolled_back_ids,
        "violations": all_violations,
    }
    return resolved, report
