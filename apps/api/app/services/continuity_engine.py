"""Cross-Chapter Continuity Checking Engine (3-Tier Hybrid Architecture).

Tier 1 (Deterministic, $0, offline):
  - Identity: title/alias splits (reusing CharacterService.get_alias_suggestions),
    transliteration drift (SequenceMatcher), and alias collisions across characters.
  - Gender: segment speaker_gender mismatches, narration pronoun/honorific contradictions
    (with multi-character sentence guard), and assigned VoiceModel gender mismatches.
  - Dialogue Attribution: broken 2-person ping-pong parity in dialogue chains,
    vocative speaker collisions ("Deculein, wait!" attributed to Deculein),
    ghost speakers never mentioned in the chapter, and POV narrator dialogue leaks.
  - Relationships: contradictory kinship/role pairs across character dossiers and
    the persisted `continuity_facts` ledger.

Tier 2 (Targeted LLM Adjudication, compact evidence packets):
  - Verifies ambiguous flagged issues via `StructuredLLMClient.complete_json` to
    separate real continuity errors from intentional plot events (disguises, flashbacks,
    promotions, soliloquies) and records token/cost telemetry.

Tier 3 (Incremental Fact Ledger Extraction):
  - Extracts compact per-chapter identity/relationship/status deltas into
    `continuity_facts`, reusable both by Deep Audit mode and the Stage B tagging hook.
"""

from __future__ import annotations

import asyncio
import hashlib
import re
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Any

from app.core.config import settings
from app.models.chapter import ChapterModel, ScriptSegmentModel
from app.models.character import CharacterModel
from app.models.continuity import ContinuityFactModel
from app.models.voice import VoiceModel
from app.schemas.continuity import (
    LLMAdjudicationBatchSchema,
    LLMChapterFactDeltaSchema,
)
from app.services.character import CharacterService
from app.services.llm_client import StructuredLLMClient
from novelova_core.logging import setup_logger
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

logger = setup_logger("novelova.continuity_engine")

ALL_CATEGORIES = ("identity", "gender", "relationship", "attribution")

# Typical DeepSeek / Flash-class API pricing ($ per 1M tokens) for rough cost telemetry
INPUT_COST_PER_1M = 0.27
CACHED_INPUT_COST_PER_1M = 0.07
OUTPUT_COST_PER_1M = 1.10

# Mutually exclusive kinship / relational roles used to spot direct contradictions
KINSHIP_NORMALIZATION: dict[str, str] = {
    "mother": "mother",
    "mom": "mother",
    "mama": "mother",
    "father": "father",
    "dad": "father",
    "papa": "father",
    "sister": "sister",
    "older sister": "sister",
    "younger sister": "sister",
    "elder sister": "sister",
    "little sister": "sister",
    "brother": "brother",
    "older brother": "brother",
    "younger brother": "brother",
    "elder brother": "brother",
    "little brother": "brother",
    "daughter": "daughter",
    "son": "son",
    "wife": "spouse",
    "husband": "spouse",
    "spouse": "spouse",
    "fiance": "fiance",
    "fiancée": "fiance",
    "fiancee": "fiance",
    "uncle": "uncle",
    "aunt": "aunt",
    "grandfather": "grandfather",
    "grandmother": "grandmother",
    "cousin": "cousin",
    "nephew": "nephew",
    "niece": "niece",
}

INCOMPATIBLE_KINSHIP_GROUPS: tuple[set[str], ...] = (
    {
        "mother",
        "father",
        "sister",
        "brother",
        "daughter",
        "son",
        "uncle",
        "aunt",
        "grandfather",
        "grandmother",
        "cousin",
        "nephew",
        "niece",
    },
)

MALE_HONORIFICS_RE = re.compile(
    r"\b(?:lord|sir|mr\.?|mister|king|prince|duke|baron|count|emperor|brother|father|uncle|grandfather|young\s+master)\s+",
    flags=re.IGNORECASE,
)
FEMALE_HONORIFICS_RE = re.compile(
    r"\b(?:lady|madam|madame|mrs\.?|ms\.?|miss|queen|princess|duchess|baroness|countess|empress|sister|mother|aunt|grandmother|young\s+miss)\s+",
    flags=re.IGNORECASE,
)

# High-confidence single-subject pronoun actions right after a character's name
_MALE_PRONOUN_CUE_RE = re.compile(r"\b(?:he|him|his|himself)\b", flags=re.IGNORECASE)
_FEMALE_PRONOUN_CUE_RE = re.compile(r"\b(?:she|her|hers|herself)\b", flags=re.IGNORECASE)

# Dialogue opening with direct vocative address: `"Deculein, wait!"` or `"Hey, Deculein!"`
_VOCATIVE_START_RE = re.compile(
    r'^["“\']?\s*(?:(?:hey|oh|ah|wait|stop|look|listen|please|well|now|no|yes)[,\s]+)?([A-Z][a-zA-Z\'\-]+(?:\s+[A-Z][a-zA-Z\'\-]+)?)\s*[,!?]',
)

ADJUDICATION_SYSTEM_PROMPT = """You are a senior audiobook continuity editor reviewing automated continuity warnings from a novel production pipeline.

For each candidate issue in the input list, examine the provided chapter excerpts, surrounding context, and character metadata, then decide:
- "confirmed": A genuine continuity, tagging, gender, identity, or relationship error that should be fixed before TTS narration.
- "plot_event": Intentional storytelling (disguise, shapeshifting, gender-bend, flashback, character talking to themselves in a mirror, rank promotion, memory/dream sequence, or an evolving relationship).
- "false_positive": The automated rule misread the prose (e.g., a pronoun referred to a different character in the scene, a name in dialogue wasn't a vocative, or two similar names are actually different people like twins/siblings).

Be conservative and evidence-grounded. Keep `rationale` concise (1-2 sentences).
If `verdict` is "confirmed" and you can clearly identify the right speaker or gender from the excerpt, populate `suggested_speaker` or `suggested_gender`; otherwise leave them null."""

FACT_EXTRACTION_SYSTEM_PROMPT = """You are a novel continuity fact-extractor.
Given a chapter's ordered text and the project's known character roster, extract ONLY explicit, concrete continuity facts stated in this chapter:
- "gender": explicit gender confirmation for a named character (predicate: "gender", object_value: "male" or "female")
- "alias": explicit alias, title, or true identity reveal (predicate: "alias_of", object_value: canonical name or alias)
- "relationship": explicit kinship, romantic, or formal relationship (predicate: e.g. "is_sister_of", "is_father_of", "is_spouse_of", "is_master_of", "is_enemy_of", object_value: other character's name)
- "status": major permanent status change (predicate: "life_status", object_value: "deceased" or "alive")

STRICT RULES:
1. Extract ONLY facts explicitly stated in this chapter. Do NOT speculate or infer weak guesses.
2. Keep the list concise (max 15 high-value facts per chapter; return an empty list if none).
3. Use canonical character names from the roster whenever obvious.
4. Include a short verbatim `evidence_quote` (<= 180 chars) from the chapter."""


@dataclass
class DetectedIssueCandidate:
    fingerprint: str
    category: str
    severity: str
    rule_code: str
    title: str
    description: str
    character_id: str | None = None
    secondary_character_id: str | None = None
    chapter_id: str | None = None
    chapter_number: int | None = None
    segment_id: str | None = None
    evidence_json: list[dict[str, Any]] = field(default_factory=list)
    suggested_action_json: dict[str, Any] | None = None
    needs_llm_verification: bool = False
    llm_verdict: str = "unreviewed"
    llm_confidence: float | None = None
    llm_rationale: str | None = None


def make_fingerprint(*parts: Any) -> str:
    raw = "|".join(str(p or "").strip().lower() for p in parts)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:48]


def estimate_llm_cost_usd(usage: dict[str, int]) -> float:
    prompt_tokens = int(usage.get("prompt_tokens") or 0)
    cached_tokens = min(prompt_tokens, int(usage.get("cached_tokens") or 0))
    uncached_prompt = max(0, prompt_tokens - cached_tokens)
    completion_tokens = int(usage.get("completion_tokens") or 0)
    cost = (
        (uncached_prompt / 1_000_000) * INPUT_COST_PER_1M
        + (cached_tokens / 1_000_000) * CACHED_INPUT_COST_PER_1M
        + (completion_tokens / 1_000_000) * OUTPUT_COST_PER_1M
    )
    return round(cost, 6)


def _normalize_gender(val: str | None) -> str | None:
    if not val:
        return None
    low = val.strip().lower()
    if low in ("male", "m", "man", "boy"):
        return "male"
    if low in ("female", "f", "woman", "girl"):
        return "female"
    if low in ("neutral", "narrator", "unknown", "other"):
        return "neutral"
    return None


def _build_excerpt(
    seg: ScriptSegmentModel,
    chapter: ChapterModel,
    chapter_segments: list[ScriptSegmentModel],
    idx: int,
    label: str | None = None,
) -> dict[str, Any]:
    before = [
        f"{s.speaker or 'Narrator'}: {s.text[:220]}"
        for s in chapter_segments[max(0, idx - 2) : idx]
        if s.text
    ]
    after = [
        f"{s.speaker or 'Narrator'}: {s.text[:220]}"
        for s in chapter_segments[idx + 1 : min(len(chapter_segments), idx + 3)]
        if s.text
    ]
    return {
        "chapter_id": chapter.id,
        "chapter_number": chapter.chapter_number,
        "chapter_title": chapter.title,
        "segment_id": seg.id,
        "order_index": seg.order_index,
        "speaker": seg.speaker,
        "speaker_gender": seg.speaker_gender,
        "text": (seg.text or "")[:500],
        "context_before": before,
        "context_after": after,
        "label": label,
    }


def _normalize_kinship(relation_text: str) -> str | None:
    low = re.sub(r"[^a-z\s']", " ", (relation_text or "").lower()).strip()
    if low in KINSHIP_NORMALIZATION:
        return KINSHIP_NORMALIZATION[low]
    for phrase, canonical in KINSHIP_NORMALIZATION.items():
        if re.search(rf"\b{re.escape(phrase)}\b", low):
            return canonical
    return None


class ContinuityEngineService:
    """3-Tier Continuity Checking Engine."""

    @classmethod
    async def run_deterministic_scan(
        cls,
        *,
        project_id: str,
        db: AsyncSession,
        chapter_start: int | None = None,
        chapter_end: int | None = None,
        categories: list[str] | None = None,
        progress_cb: Callable[[int, str, str], None] | None = None,
    ) -> tuple[list[DetectedIssueCandidate], dict[str, int]]:
        """Execute all Tier 1 deterministic checks ($0, fast, offline)."""
        active_categories = set(categories or ALL_CATEGORIES)

        if progress_cb:
            progress_cb(5, "loading", "Loading characters, chapters, and segments...")

        characters = await CharacterService.get_project_characters(project_id, db)
        char_by_id = {c.id: c for c in characters}
        char_by_lower_name: dict[str, CharacterModel] = {}
        for c in characters:
            char_by_lower_name[c.name.strip().lower()] = c
            for alias in c.aliases or []:
                if alias and alias.strip():
                    char_by_lower_name.setdefault(alias.strip().lower(), c)

        ch_stmt = (
            select(ChapterModel)
            .where(ChapterModel.project_id == project_id)
            .order_by(ChapterModel.order_index.asc(), ChapterModel.chapter_number.asc())
        )
        if chapter_start is not None:
            ch_stmt = ch_stmt.where(ChapterModel.chapter_number >= chapter_start)
        if chapter_end is not None:
            ch_stmt = ch_stmt.where(ChapterModel.chapter_number <= chapter_end)
        chapters = list((await db.execute(ch_stmt)).scalars().all())
        chapter_ids = [ch.id for ch in chapters]
        chapter_by_id = {ch.id: ch for ch in chapters}

        segments_by_chapter: dict[str, list[ScriptSegmentModel]] = defaultdict(list)
        total_segments = 0
        if chapter_ids:
            seg_stmt = (
                select(ScriptSegmentModel)
                .where(ScriptSegmentModel.chapter_id.in_(chapter_ids))
                .order_by(ScriptSegmentModel.chapter_id.asc(), ScriptSegmentModel.order_index.asc())
            )
            for seg in (await db.execute(seg_stmt)).scalars().all():
                segments_by_chapter[seg.chapter_id].append(seg)
                total_segments += 1

        candidates: list[DetectedIssueCandidate] = []

        if "identity" in active_categories:
            if progress_cb:
                progress_cb(
                    18,
                    "identity",
                    "Checking character identities, aliases, and transliterations...",
                )
            candidates.extend(
                await cls._detect_identity_issues(
                    project_id=project_id,
                    characters=characters,
                    char_by_id=char_by_id,
                    db=db,
                )
            )

        if "gender" in active_categories:
            if progress_cb:
                progress_cb(
                    34,
                    "gender",
                    "Checking gender consistency across chapters, narration, and voices...",
                )
            candidates.extend(
                await cls._detect_gender_issues(
                    characters=characters,
                    char_by_id=char_by_id,
                    chapters=chapters,
                    segments_by_chapter=segments_by_chapter,
                    db=db,
                )
            )

        if "attribution" in active_categories:
            if progress_cb:
                progress_cb(
                    52,
                    "attribution",
                    "Auditing dialogue attribution, ping-pong chains, and scene presence...",
                )
            candidates.extend(
                cls._detect_attribution_issues(
                    characters=characters,
                    char_by_id=char_by_id,
                    char_by_lower_name=char_by_lower_name,
                    chapters=chapters,
                    segments_by_chapter=segments_by_chapter,
                )
            )

        if "relationship" in active_categories:
            if progress_cb:
                progress_cb(
                    68,
                    "relationship",
                    "Cross-checking character dossiers and relationship fact ledger...",
                )
            candidates.extend(
                await cls._detect_relationship_issues(
                    project_id=project_id,
                    characters=characters,
                    char_by_lower_name=char_by_lower_name,
                    chapter_by_id=chapter_by_id,
                    db=db,
                )
            )

        # Deduplicate by fingerprint within a single scan
        deduped: dict[str, DetectedIssueCandidate] = {}
        for item in candidates:
            if item.fingerprint not in deduped:
                deduped[item.fingerprint] = item

        stats = {
            "chapters_scanned": len(chapters),
            "segments_scanned": total_segments,
        }
        return list(deduped.values()), stats

    @classmethod
    async def _detect_identity_issues(
        cls,
        *,
        project_id: str,
        characters: list[CharacterModel],
        char_by_id: dict[str, CharacterModel],
        db: AsyncSession,
    ) -> list[DetectedIssueCandidate]:
        issues: list[DetectedIssueCandidate] = []
        seen_pair_ids: set[tuple[str, str]] = set()

        # 1. Reuse existing title-strip & token-overlap alias suggestions
        alias_suggestions = await CharacterService.get_alias_suggestions(project_id, db)
        for sug in alias_suggestions:
            pair_key = tuple(sorted((sug.source_character_id, sug.target_character_id)))
            seen_pair_ids.add(pair_key)
            src = char_by_id.get(sug.source_character_id)
            tgt = char_by_id.get(sug.target_character_id)
            if not src or not tgt:
                continue

            issues.append(
                DetectedIssueCandidate(
                    fingerprint=make_fingerprint("IDENTITY_ALIAS_SPLIT", pair_key[0], pair_key[1]),
                    category="identity",
                    severity="warning",
                    rule_code="IDENTITY_ALIAS_SPLIT",
                    title=f"Possible split character: '{src.name}' and '{tgt.name}'",
                    description=(
                        f"{sug.reason}. '{src.name}' ({src.dialogue_count} lines) and "
                        f"'{tgt.name}' ({tgt.dialogue_count} lines) may be the same character "
                        "tracked under separate entries."
                    ),
                    character_id=tgt.id,
                    secondary_character_id=src.id,
                    evidence_json=[
                        {
                            "label": "Canonical candidate",
                            "speaker": tgt.name,
                            "speaker_gender": tgt.gender,
                            "text": f"{tgt.name} — {tgt.dialogue_count} dialogue lines (chapters: {tgt.chapters_span or 'n/a'})",
                        },
                        {
                            "label": "Possible duplicate",
                            "speaker": src.name,
                            "speaker_gender": src.gender,
                            "text": f"{src.name} — {src.dialogue_count} dialogue lines (chapters: {src.chapters_span or 'n/a'})",
                        },
                    ],
                    suggested_action_json={
                        "type": "merge_characters",
                        "label": f"Merge '{src.name}' into '{tgt.name}'",
                        "params": {
                            "source_character_id": src.id,
                            "target_character_id": tgt.id,
                            "source_name": src.name,
                            "target_name": tgt.name,
                        },
                    },
                    needs_llm_verification=True,
                )
            )

        # 2. Fuzzy transliteration drift (e.g., "Yeriel" vs "Yerial", "Deculein" vs "Deculain")
        eligible = [
            c
            for c in characters
            if not c.is_general and not c.is_system and len(c.name.strip()) >= 5
        ]
        for i, c1 in enumerate(eligible):
            n1 = c1.name.strip().lower()
            for c2 in eligible[i + 1 :]:
                pair_key = tuple(sorted((c1.id, c2.id)))
                if pair_key in seen_pair_ids:
                    continue
                n2 = c2.name.strip().lower()
                if n1 == n2 or abs(len(n1) - len(n2)) > 2:
                    continue
                # Avoid flagging completely different short prefixes
                if n1[0] != n2[0]:
                    continue
                ratio = SequenceMatcher(None, n1, n2).ratio()
                if ratio >= 0.82:
                    seen_pair_ids.add(pair_key)
                    target, source = (
                        (c1, c2) if c1.dialogue_count >= c2.dialogue_count else (c2, c1)
                    )
                    issues.append(
                        DetectedIssueCandidate(
                            fingerprint=make_fingerprint(
                                "IDENTITY_TRANSLITERATION_DRIFT", pair_key[0], pair_key[1]
                            ),
                            category="identity",
                            severity="warning",
                            rule_code="IDENTITY_TRANSLITERATION_DRIFT",
                            title=f"Spelling/transliteration drift: '{source.name}' vs '{target.name}'",
                            description=(
                                f"Character names '{source.name}' and '{target.name}' are {int(ratio * 100)}% similar "
                                "and may be inconsistent romanizations or typos for the same character."
                            ),
                            character_id=target.id,
                            secondary_character_id=source.id,
                            evidence_json=[
                                {
                                    "label": "Primary spelling",
                                    "speaker": target.name,
                                    "speaker_gender": target.gender,
                                    "text": f"{target.name} ({target.dialogue_count} lines, chapters: {target.chapters_span or 'n/a'})",
                                },
                                {
                                    "label": "Similar spelling",
                                    "speaker": source.name,
                                    "speaker_gender": source.gender,
                                    "text": f"{source.name} ({source.dialogue_count} lines, chapters: {source.chapters_span or 'n/a'})",
                                },
                            ],
                            suggested_action_json={
                                "type": "merge_characters",
                                "label": f"Merge '{source.name}' into '{target.name}'",
                                "params": {
                                    "source_character_id": source.id,
                                    "target_character_id": target.id,
                                    "source_name": source.name,
                                    "target_name": target.name,
                                },
                            },
                            needs_llm_verification=True,
                        )
                    )

        # 3. Alias collisions (same alias attached to two distinct characters)
        alias_owners: dict[str, list[CharacterModel]] = defaultdict(list)
        for c in characters:
            if c.is_general or c.is_system:
                continue
            for alias in c.aliases or []:
                norm = alias.strip().lower()
                if norm and len(norm) >= 2:
                    alias_owners[norm].append(c)

        for alias_norm, owners in alias_owners.items():
            unique_owners = list({o.id: o for o in owners}.values())
            if len(unique_owners) < 2:
                continue
            unique_owners.sort(key=lambda x: x.dialogue_count, reverse=True)
            c_primary, c_other = unique_owners[0], unique_owners[1]
            pair_key = tuple(sorted((c_primary.id, c_other.id)))
            issues.append(
                DetectedIssueCandidate(
                    fingerprint=make_fingerprint(
                        "IDENTITY_ALIAS_COLLISION", alias_norm, pair_key[0], pair_key[1]
                    ),
                    category="identity",
                    severity="error",
                    rule_code="IDENTITY_ALIAS_COLLISION",
                    title=f"Alias '{alias_norm}' is shared by '{c_primary.name}' and '{c_other.name}'",
                    description=(
                        f"Both '{c_primary.name}' and '{c_other.name}' list '{alias_norm}' as an alias. "
                        "This can cause ambiguous speaker resolution across chapters."
                    ),
                    character_id=c_primary.id,
                    secondary_character_id=c_other.id,
                    evidence_json=[
                        {
                            "label": c_primary.name,
                            "speaker": c_primary.name,
                            "text": f"Aliases: {', '.join(c_primary.aliases or [])}",
                        },
                        {
                            "label": c_other.name,
                            "speaker": c_other.name,
                            "text": f"Aliases: {', '.join(c_other.aliases or [])}",
                        },
                    ],
                    suggested_action_json={
                        "type": "merge_characters",
                        "label": f"Merge '{c_other.name}' into '{c_primary.name}'",
                        "params": {
                            "source_character_id": c_other.id,
                            "target_character_id": c_primary.id,
                            "source_name": c_other.name,
                            "target_name": c_primary.name,
                        },
                    },
                    needs_llm_verification=False,
                )
            )

        return issues

    @classmethod
    async def _detect_gender_issues(
        cls,
        *,
        characters: list[CharacterModel],
        char_by_id: dict[str, CharacterModel],
        chapters: list[ChapterModel],
        segments_by_chapter: dict[str, list[ScriptSegmentModel]],
        db: AsyncSession,
    ) -> list[DetectedIssueCandidate]:
        issues: list[DetectedIssueCandidate] = []

        # Preload assigned voices to check voice-gender alignment
        voice_ids = [c.assigned_voice_id for c in characters if c.assigned_voice_id]
        voices_by_id: dict[str, VoiceModel] = {}
        if voice_ids:
            v_stmt = select(VoiceModel).where(VoiceModel.id.in_(voice_ids))
            for v in (await db.execute(v_stmt)).scalars().all():
                voices_by_id[v.id] = v

        # 1. Assigned voice gender mismatch
        for c in characters:
            if c.is_system or c.is_general or not c.assigned_voice_id:
                continue
            char_gender = _normalize_gender(c.gender)
            voice = voices_by_id.get(c.assigned_voice_id)
            if not voice or char_gender not in ("male", "female"):
                continue
            voice_gender = _normalize_gender(voice.gender)
            if voice_gender in ("male", "female") and voice_gender != char_gender:
                issues.append(
                    DetectedIssueCandidate(
                        fingerprint=make_fingerprint("GENDER_VOICE_MISMATCH", c.id, voice.id),
                        category="gender",
                        severity="error",
                        rule_code="GENDER_VOICE_MISMATCH",
                        title=f"Voice gender mismatch for '{c.name}'",
                        description=(
                            f"Character '{c.name}' is marked as '{char_gender}', but assigned voice "
                            f"'{voice.name}' is '{voice_gender}'."
                        ),
                        character_id=c.id,
                        evidence_json=[
                            {
                                "label": "Character profile",
                                "speaker": c.name,
                                "speaker_gender": char_gender,
                                "text": f"Character '{c.name}' gender: {char_gender}; assigned voice: {voice.name} ({voice_gender})",
                            }
                        ],
                        suggested_action_json={
                            "type": "update_character_gender",
                            "label": f"Change '{c.name}' gender to '{voice_gender}'",
                            "params": {
                                "character_id": c.id,
                                "gender": voice_gender,
                            },
                        },
                        needs_llm_verification=False,
                    )
                )

        # 2. Segment speaker_gender conflict vs CharacterModel.gender
        # Track gender votes per character across chapters to detect mid-novel flips
        gender_conflicts_by_char: dict[
            str, list[tuple[ChapterModel, ScriptSegmentModel, int, str]]
        ] = defaultdict(list)
        pronoun_evidence_by_char: dict[
            str, list[tuple[ChapterModel, ScriptSegmentModel, int, str]]
        ] = defaultdict(list)

        # Build regex patterns for named characters to scan adjacent narration safely
        named_chars = [
            c
            for c in characters
            if not c.is_system and not c.is_general and len(c.name.strip()) >= 3
        ]
        all_char_names_lower = {c.name.strip().lower() for c in named_chars}

        for chapter in chapters:
            segs = segments_by_chapter.get(chapter.id, [])
            for idx, seg in enumerate(segs):
                if not seg.character_id or seg.character_id not in char_by_id:
                    continue
                char = char_by_id[seg.character_id]
                if char.is_system or char.is_general:
                    continue

                char_gender = _normalize_gender(char.gender)
                seg_gender = _normalize_gender(seg.speaker_gender)

                if (
                    char_gender in ("male", "female")
                    and seg_gender in ("male", "female")
                    and seg_gender != char_gender
                ):
                    gender_conflicts_by_char[char.id].append((chapter, seg, idx, seg_gender))

                # 3. Check ±1 adjacent narration for explicit honorific/pronoun contradiction
                if char_gender in ("male", "female") and seg.is_dialogue:
                    name_escaped = re.escape(char.name.strip())
                    name_pat = re.compile(rf"\b{name_escaped}\b", flags=re.IGNORECASE)
                    for neighbor_idx in (idx - 1, idx + 1):
                        if neighbor_idx < 0 or neighbor_idx >= len(segs):
                            continue
                        nseg = segs[neighbor_idx]
                        if nseg.is_dialogue or not nseg.text:
                            continue
                        ntext = nseg.text
                        if not name_pat.search(ntext):
                            continue

                        # Guard: skip narration mentioning multiple different named characters
                        other_names_present = sum(
                            1
                            for other_name in all_char_names_lower
                            if other_name != char.name.strip().lower()
                            and len(other_name) >= 4
                            and other_name in ntext.lower()
                        )
                        if other_names_present > 0:
                            continue

                        # Check explicit honorific directly before character name
                        inferred_narration_gender: str | None = None
                        if re.search(
                            rf"{MALE_HONORIFICS_RE.pattern}{name_escaped}\b",
                            ntext,
                            flags=re.IGNORECASE,
                        ):
                            inferred_narration_gender = "male"
                        elif re.search(
                            rf"{FEMALE_HONORIFICS_RE.pattern}{name_escaped}\b",
                            ntext,
                            flags=re.IGNORECASE,
                        ):
                            inferred_narration_gender = "female"
                        else:
                            has_male = bool(_MALE_PRONOUN_CUE_RE.search(ntext))
                            has_female = bool(_FEMALE_PRONOUN_CUE_RE.search(ntext))
                            if has_male and not has_female:
                                inferred_narration_gender = "male"
                            elif has_female and not has_male:
                                inferred_narration_gender = "female"

                        if inferred_narration_gender and inferred_narration_gender != char_gender:
                            pronoun_evidence_by_char[char.id].append(
                                (chapter, nseg, neighbor_idx, inferred_narration_gender)
                            )

        # Emit consolidated segment gender conflict issues (one per character + conflicting gender)
        for char_id, hits in gender_conflicts_by_char.items():
            char = char_by_id[char_id]
            by_gender: dict[str, list[tuple[ChapterModel, ScriptSegmentModel, int]]] = defaultdict(
                list
            )
            for ch, seg, idx, g in hits:
                by_gender[g].append((ch, seg, idx))

            for conflicting_gender, group in by_gender.items():
                first_ch, first_seg, first_idx = group[0]
                chapters_list = sorted({ch.chapter_number for ch, _, _ in group})
                excerpts = [
                    _build_excerpt(
                        seg,
                        ch,
                        segments_by_chapter[ch.id],
                        idx,
                        label=f"Tagged as '{conflicting_gender}' (Ch. {ch.chapter_number})",
                    )
                    for ch, seg, idx in group[:3]
                ]
                issues.append(
                    DetectedIssueCandidate(
                        fingerprint=make_fingerprint(
                            "GENDER_SEGMENT_CONFLICT", char.id, conflicting_gender
                        ),
                        category="gender",
                        severity="error",
                        rule_code="GENDER_SEGMENT_CONFLICT",
                        title=f"Gender conflict for '{char.name}': '{char.gender}' vs '{conflicting_gender}'",
                        description=(
                            f"Character '{char.name}' is set to '{char.gender}', but {len(group)} dialogue "
                            f"segment(s) across chapter(s) {', '.join(map(str, chapters_list[:6]))} "
                            f"are tagged with speaker_gender='{conflicting_gender}'."
                        ),
                        character_id=char.id,
                        chapter_id=first_ch.id,
                        chapter_number=first_ch.chapter_number,
                        segment_id=first_seg.id,
                        evidence_json=excerpts,
                        suggested_action_json={
                            "type": "sync_segment_gender",
                            "label": f"Sync {len(group)} segment(s) to '{char.gender}'",
                            "params": {
                                "character_id": char.id,
                                "gender": _normalize_gender(char.gender) or "male",
                                "segment_ids": [seg.id for _, seg, _ in group],
                            },
                        },
                        needs_llm_verification=False,
                    )
                )

        # Emit narration pronoun/honorific contradictions (require >= 2 cues or explicit honorific)
        for char_id, hits in pronoun_evidence_by_char.items():
            char = char_by_id[char_id]
            by_gender_p: dict[str, list[tuple[ChapterModel, ScriptSegmentModel, int]]] = (
                defaultdict(list)
            )
            for ch, seg, idx, g in hits:
                by_gender_p[g].append((ch, seg, idx))

            for inferred_gender, group in by_gender_p.items():
                # Deduplicate by segment id
                unique_group: list[tuple[ChapterModel, ScriptSegmentModel, int]] = []
                seen_sids: set[str] = set()
                for item in group:
                    if item[1].id not in seen_sids:
                        seen_sids.add(item[1].id)
                        unique_group.append(item)

                if not unique_group:
                    continue
                first_ch, first_seg, first_idx = unique_group[0]
                excerpts = [
                    _build_excerpt(
                        seg,
                        ch,
                        segments_by_chapter[ch.id],
                        idx,
                        label=f"Narration suggests '{inferred_gender}' (Ch. {ch.chapter_number})",
                    )
                    for ch, seg, idx in unique_group[:3]
                ]
                issues.append(
                    DetectedIssueCandidate(
                        fingerprint=make_fingerprint(
                            "GENDER_NARRATION_PRONOUN_CONFLICT", char.id, inferred_gender
                        ),
                        category="gender",
                        severity="warning",
                        rule_code="GENDER_NARRATION_PRONOUN_CONFLICT",
                        title=f"Narration pronouns suggest '{char.name}' is {inferred_gender}",
                        description=(
                            f"Character '{char.name}' is currently '{char.gender}', but {len(unique_group)} "
                            f"adjacent narration segment(s) use {inferred_gender} pronouns or honorifics."
                        ),
                        character_id=char.id,
                        chapter_id=first_ch.id,
                        chapter_number=first_ch.chapter_number,
                        segment_id=first_seg.id,
                        evidence_json=excerpts,
                        suggested_action_json={
                            "type": "update_character_gender",
                            "label": f"Update '{char.name}' gender to '{inferred_gender}'",
                            "params": {
                                "character_id": char.id,
                                "gender": inferred_gender,
                            },
                        },
                        needs_llm_verification=True,
                    )
                )

        return issues

    @classmethod
    def _detect_attribution_issues(
        cls,
        *,
        characters: list[CharacterModel],
        char_by_id: dict[str, CharacterModel],
        char_by_lower_name: dict[str, CharacterModel],
        chapters: list[ChapterModel],
        segments_by_chapter: dict[str, list[ScriptSegmentModel]],
    ) -> list[DetectedIssueCandidate]:
        issues: list[DetectedIssueCandidate] = []

        # Build lookup of name + aliases per character for chapter presence checks
        char_search_terms: dict[str, list[str]] = {}
        for c in characters:
            terms = [c.name.strip().lower()]
            for a in c.aliases or []:
                if a and len(a.strip()) >= 3:
                    terms.append(a.strip().lower())
            # Also allow surname/first-name token if >= 4 chars
            for part in c.name.strip().split():
                if len(part) >= 4:
                    terms.append(part.lower())
            char_search_terms[c.id] = list(dict.fromkeys(terms))

        for chapter in chapters:
            segs = segments_by_chapter.get(chapter.id, [])
            if not segs:
                continue

            # Full chapter narration text for ghost-speaker check
            narration_blob = "\n".join((s.text or "").lower() for s in segs if not s.is_dialogue)
            full_chapter_blob = "\n".join((s.text or "").lower() for s in segs)

            # Group dialogue chains for ping-pong parity checking
            chains: dict[str, list[tuple[int, ScriptSegmentModel]]] = defaultdict(list)

            for idx, seg in enumerate(segs):
                if not seg.is_dialogue:
                    continue

                speaker_clean = (seg.speaker or "").strip()
                speaker_low = speaker_clean.lower()

                # 1. POV Narrator leak on spoken double-quoted dialogue
                if not seg.is_internal_thought and seg.delivery_type == "dialogue":
                    if speaker_low in ("narrator", "i", "me", ""):
                        issues.append(
                            DetectedIssueCandidate(
                                fingerprint=make_fingerprint("ATTR_POV_NARRATOR_LEAK", seg.id),
                                category="attribution",
                                severity="error",
                                rule_code="ATTR_POV_NARRATOR_LEAK",
                                title=f"Spoken dialogue attributed to '{speaker_clean or 'Unassigned'}' in Ch. {chapter.chapter_number}",
                                description=(
                                    "Spoken dialogue should be attributed to a character (or protagonist in 1st-person POV), "
                                    "not to the Narrator or a bare pronoun."
                                ),
                                chapter_id=chapter.id,
                                chapter_number=chapter.chapter_number,
                                segment_id=seg.id,
                                evidence_json=[
                                    _build_excerpt(
                                        seg, chapter, segs, idx, label="Spoken dialogue leak"
                                    )
                                ],
                                suggested_action_json={
                                    "type": "manual_review",
                                    "label": "Review speaker in Script",
                                    "params": {
                                        "chapter_id": chapter.id,
                                        "segment_id": seg.id,
                                    },
                                },
                                needs_llm_verification=True,
                            )
                        )

                # 2. Vocative collision: `"Deculein, wait!"` attributed to Deculein
                if speaker_clean and speaker_low not in (
                    "narrator",
                    "general male",
                    "general female",
                ):
                    m_voc = _VOCATIVE_START_RE.match(seg.text or "")
                    if m_voc:
                        addressed = m_voc.group(1).strip().lower()
                        char = char_by_id.get(seg.character_id or "") or char_by_lower_name.get(
                            speaker_low
                        )
                        speaker_terms = {speaker_low}
                        if char:
                            speaker_terms.update(char_search_terms.get(char.id, []))
                        if addressed in speaker_terms and len(addressed) >= 3:
                            # Suggest previous different speaker if adjacent
                            prev_speaker = None
                            prev_char_id = None
                            for back in range(idx - 1, max(-1, idx - 4), -1):
                                bseg = segs[back]
                                if (
                                    bseg.is_dialogue
                                    and bseg.speaker
                                    and bseg.speaker.strip().lower() != speaker_low
                                ):
                                    prev_speaker = bseg.speaker.strip()
                                    prev_char_id = bseg.character_id
                                    break

                            suggested_action = (
                                {
                                    "type": "reassign_segment_speaker",
                                    "label": f"Reassign speaker to '{prev_speaker}'",
                                    "params": {
                                        "segment_id": seg.id,
                                        "speaker": prev_speaker,
                                        "character_id": prev_char_id,
                                    },
                                }
                                if prev_speaker
                                else {
                                    "type": "manual_review",
                                    "label": "Review speaker in Script",
                                    "params": {"chapter_id": chapter.id, "segment_id": seg.id},
                                }
                            )
                            issues.append(
                                DetectedIssueCandidate(
                                    fingerprint=make_fingerprint(
                                        "ATTR_VOCATIVE_COLLISION", seg.id, addressed
                                    ),
                                    category="attribution",
                                    severity="warning",
                                    rule_code="ATTR_VOCATIVE_COLLISION",
                                    title=f"Possible vocative misattribution for '{speaker_clean}' in Ch. {chapter.chapter_number}",
                                    description=(
                                        f"Dialogue opens by addressing '{m_voc.group(1)}', yet is attributed to "
                                        f"'{speaker_clean}'. Usually the addressed person is the listener, not the speaker."
                                    ),
                                    character_id=char.id if char else seg.character_id,
                                    chapter_id=chapter.id,
                                    chapter_number=chapter.chapter_number,
                                    segment_id=seg.id,
                                    evidence_json=[
                                        _build_excerpt(
                                            seg, chapter, segs, idx, label="Vocative collision"
                                        )
                                    ],
                                    suggested_action_json=suggested_action,
                                    needs_llm_verification=True,
                                )
                            )

                if seg.dialogue_chain_id:
                    chains[seg.dialogue_chain_id].append((idx, seg))

            # 3. Ping-pong parity check inside 2-speaker dialogue chains
            for chain_id, chain_items in chains.items():
                if len(chain_items) < 3:
                    continue
                speakers_in_chain = [
                    (s.speaker or "").strip() for _, s in chain_items if (s.speaker or "").strip()
                ]
                unique_speakers = list(dict.fromkeys(speakers_in_chain))
                if len(unique_speakers) != 2:
                    continue

                for pos in range(1, len(chain_items)):
                    prev_idx, prev_seg = chain_items[pos - 1]
                    curr_idx, curr_seg = chain_items[pos]
                    # Only flag if immediately consecutive (no intervening narration segment)
                    if curr_idx != prev_idx + 1:
                        continue
                    prev_sp = (prev_seg.speaker or "").strip()
                    curr_sp = (curr_seg.speaker or "").strip()
                    if not prev_sp or prev_sp != curr_sp:
                        continue
                    other_speaker = (
                        unique_speakers[1] if unique_speakers[0] == curr_sp else unique_speakers[0]
                    )
                    other_char = char_by_lower_name.get(other_speaker.lower())
                    issues.append(
                        DetectedIssueCandidate(
                            fingerprint=make_fingerprint(
                                "ATTR_PINGPONG_PARITY", chain_id, curr_seg.id
                            ),
                            category="attribution",
                            severity="warning",
                            rule_code="ATTR_PINGPONG_PARITY",
                            title=f"Broken turn alternation for '{curr_sp}' in Ch. {chapter.chapter_number}",
                            description=(
                                f"In a 2-person rapid dialogue exchange between '{unique_speakers[0]}' and "
                                f"'{unique_speakers[1]}', '{curr_sp}' is attributed two consecutive turns "
                                "with no narrative break."
                            ),
                            character_id=curr_seg.character_id,
                            chapter_id=chapter.id,
                            chapter_number=chapter.chapter_number,
                            segment_id=curr_seg.id,
                            evidence_json=[
                                _build_excerpt(
                                    prev_seg, chapter, segs, prev_idx, label="Previous turn"
                                ),
                                _build_excerpt(
                                    curr_seg, chapter, segs, curr_idx, label="Repeated speaker"
                                ),
                            ],
                            suggested_action_json={
                                "type": "reassign_segment_speaker",
                                "label": f"Reassign turn to '{other_speaker}'",
                                "params": {
                                    "segment_id": curr_seg.id,
                                    "speaker": other_speaker,
                                    "character_id": other_char.id if other_char else None,
                                },
                            },
                            needs_llm_verification=True,
                        )
                    )

            # 4. Ghost speaker check (speaker attributed in chapter but never mentioned in chapter text)
            if len(narration_blob) >= 200:
                chapter_speakers: dict[str, list[tuple[int, ScriptSegmentModel]]] = defaultdict(
                    list
                )
                for idx, seg in enumerate(segs):
                    if seg.is_dialogue and seg.character_id and seg.character_id in char_by_id:
                        chapter_speakers[seg.character_id].append((idx, seg))

                for char_id, char_segs in chapter_speakers.items():
                    char = char_by_id[char_id]
                    if char.is_system or char.is_general:
                        continue
                    # Skip likely 1st-person protagonist (highest dialogue count in project)
                    if char.dialogue_count > 0 and all(
                        char.dialogue_count >= other.dialogue_count
                        for other in characters
                        if not other.is_system and not other.is_general
                    ):
                        continue

                    terms = char_search_terms.get(char.id, [char.name.lower()])
                    mentioned = any(term in full_chapter_blob for term in terms)
                    if not mentioned:
                        first_idx, first_seg = char_segs[0]
                        issues.append(
                            DetectedIssueCandidate(
                                fingerprint=make_fingerprint(
                                    "ATTR_GHOST_SPEAKER", chapter.id, char.id
                                ),
                                category="attribution",
                                severity="warning",
                                rule_code="ATTR_GHOST_SPEAKER",
                                title=f"'{char.name}' speaks in Ch. {chapter.chapter_number} without appearing in text",
                                description=(
                                    f"'{char.name}' is attributed {len(char_segs)} line(s) in Chapter {chapter.chapter_number}, "
                                    "but neither their name nor any known alias appears anywhere in the chapter text. "
                                    "This can indicate a tagging leak from the global character roster."
                                ),
                                character_id=char.id,
                                chapter_id=chapter.id,
                                chapter_number=chapter.chapter_number,
                                segment_id=first_seg.id,
                                evidence_json=[
                                    _build_excerpt(
                                        first_seg,
                                        chapter,
                                        segs,
                                        first_idx,
                                        label="Unmentioned speaker",
                                    )
                                ],
                                suggested_action_json={
                                    "type": "manual_review",
                                    "label": "Inspect scene in Script",
                                    "params": {
                                        "chapter_id": chapter.id,
                                        "segment_id": first_seg.id,
                                    },
                                },
                                needs_llm_verification=True,
                            )
                        )

        return issues

    @classmethod
    async def _detect_relationship_issues(
        cls,
        *,
        project_id: str,
        characters: list[CharacterModel],
        char_by_lower_name: dict[str, CharacterModel],
        chapter_by_id: dict[str, ChapterModel],
        db: AsyncSession,
    ) -> list[DetectedIssueCandidate]:
        issues: list[DetectedIssueCandidate] = []

        # 1. Cross-check dossier relationships for incompatible kinship definitions
        pair_kinship: dict[tuple[str, str], list[tuple[CharacterModel, str, str]]] = defaultdict(
            list
        )
        for char in characters:
            dossier = char.dossier or {}
            rels = dossier.get("relationships") if isinstance(dossier, dict) else None
            if not isinstance(rels, list):
                continue
            for rel in rels:
                if not isinstance(rel, dict):
                    continue
                other_name = str(rel.get("character") or "").strip()
                rel_desc = str(rel.get("relation") or "").strip()
                if not other_name or not rel_desc:
                    continue
                kin = _normalize_kinship(rel_desc)
                if not kin:
                    continue
                other_char = char_by_lower_name.get(other_name.lower())
                subj_key = char.id
                obj_key = other_char.id if other_char else other_name.lower()
                pair_kinship[(subj_key, obj_key)].append((char, rel_desc, kin))

        for (subj_key, obj_key), entries in pair_kinship.items():
            distinct_kins = list(dict.fromkeys(k for _, _, k in entries))
            if len(distinct_kins) >= 2:
                char = entries[0][0]
                issues.append(
                    DetectedIssueCandidate(
                        fingerprint=make_fingerprint(
                            "REL_DOSSIER_CONTRADICTION", subj_key, obj_key
                        ),
                        category="relationship",
                        severity="warning",
                        rule_code="REL_DOSSIER_CONTRADICTION",
                        title=f"Conflicting dossier relationships for '{char.name}'",
                        description=(
                            f"Character dossier for '{char.name}' lists conflicting kinship roles "
                            f"({', '.join(distinct_kins)}) for the same related character."
                        ),
                        character_id=char.id,
                        evidence_json=[
                            {
                                "label": f"Dossier entry ({kin})",
                                "speaker": char.name,
                                "text": desc,
                            }
                            for _, desc, kin in entries[:3]
                        ],
                        suggested_action_json={
                            "type": "manual_review",
                            "label": "Review character dossier",
                            "params": {"character_id": char.id},
                        },
                        needs_llm_verification=True,
                    )
                )

        # 2. Cross-check persisted `continuity_facts` ledger for contradictions across chapters
        fact_stmt = (
            select(ContinuityFactModel)
            .where(ContinuityFactModel.project_id == project_id)
            .order_by(
                ContinuityFactModel.chapter_number.asc(), ContinuityFactModel.created_at.asc()
            )
        )
        facts = list((await db.execute(fact_stmt)).scalars().all())
        if not facts:
            return issues

        # Group relationship facts by (subject, object) pair
        rel_facts_by_pair: dict[tuple[str, str], list[ContinuityFactModel]] = defaultdict(list)
        gender_facts_by_subj: dict[str, list[ContinuityFactModel]] = defaultdict(list)
        status_facts_by_subj: dict[str, list[ContinuityFactModel]] = defaultdict(list)

        for f in facts:
            subj_key = (f.subject_character_id or f.subject_name).strip().lower()
            if f.fact_type == "relationship":
                obj_key = (f.object_character_id or f.object_value).strip().lower()
                rel_facts_by_pair[(subj_key, obj_key)].append(f)
            elif f.fact_type == "gender":
                gender_facts_by_subj[subj_key].append(f)
            elif f.fact_type == "status" and f.predicate == "life_status":
                status_facts_by_subj[subj_key].append(f)

        # Check incompatible kinship predicates in fact ledger
        for (subj_key, obj_key), pair_facts in rel_facts_by_pair.items():
            kin_to_fact: dict[str, ContinuityFactModel] = {}
            for f in pair_facts:
                kin = _normalize_kinship(f.predicate.replace("_", " "))
                if kin and kin not in kin_to_fact:
                    kin_to_fact[kin] = f
            if len(kin_to_fact) >= 2:
                kins = list(kin_to_fact.keys())
                # Check if they belong to the same mutually exclusive kinship group
                in_conflict = any(len(set(kins) & grp) >= 2 for grp in INCOMPATIBLE_KINSHIP_GROUPS)
                if in_conflict:
                    f1, f2 = kin_to_fact[kins[0]], kin_to_fact[kins[1]]
                    ch1 = chapter_by_id.get(f1.chapter_id or "")
                    ch2 = chapter_by_id.get(f2.chapter_id or "")
                    issues.append(
                        DetectedIssueCandidate(
                            fingerprint=make_fingerprint(
                                "REL_FACT_CONFLICT", subj_key, obj_key, sorted(kins[:2])
                            ),
                            category="relationship",
                            severity="warning",
                            rule_code="REL_FACT_CONFLICT",
                            title=f"Relationship contradiction: '{f1.subject_name}' & '{f1.object_value}'",
                            description=(
                                f"In Chapter {f1.chapter_number}, '{f1.subject_name}' is described as "
                                f"'{f1.predicate}' '{f1.object_value}', but in Chapter {f2.chapter_number} "
                                f"as '{f2.predicate}'."
                            ),
                            character_id=f1.subject_character_id,
                            secondary_character_id=f1.object_character_id,
                            chapter_id=f2.chapter_id,
                            chapter_number=f2.chapter_number,
                            segment_id=f2.segment_id,
                            evidence_json=[
                                {
                                    "chapter_id": f1.chapter_id,
                                    "chapter_number": f1.chapter_number,
                                    "chapter_title": ch1.title if ch1 else None,
                                    "segment_id": f1.segment_id,
                                    "label": f"Ch. {f1.chapter_number}: {f1.predicate}",
                                    "text": f1.evidence_quote
                                    or f"{f1.subject_name} {f1.predicate} {f1.object_value}",
                                },
                                {
                                    "chapter_id": f2.chapter_id,
                                    "chapter_number": f2.chapter_number,
                                    "chapter_title": ch2.title if ch2 else None,
                                    "segment_id": f2.segment_id,
                                    "label": f"Ch. {f2.chapter_number}: {f2.predicate}",
                                    "text": f2.evidence_quote
                                    or f"{f2.subject_name} {f2.predicate} {f2.object_value}",
                                },
                            ],
                            suggested_action_json={
                                "type": "manual_review",
                                "label": f"Inspect Ch. {f2.chapter_number}",
                                "params": {
                                    "chapter_id": f2.chapter_id,
                                    "segment_id": f2.segment_id,
                                },
                            },
                            needs_llm_verification=True,
                        )
                    )

        # Check gender contradictions across chapters in fact ledger
        for subj_key, g_facts in gender_facts_by_subj.items():
            seen_genders: dict[str, ContinuityFactModel] = {}
            for f in g_facts:
                g = _normalize_gender(f.object_value)
                if g in ("male", "female") and g not in seen_genders:
                    seen_genders[g] = f
            if len(seen_genders) >= 2:
                f_m, f_f = seen_genders["male"], seen_genders["female"]
                issues.append(
                    DetectedIssueCandidate(
                        fingerprint=make_fingerprint("GENDER_FACT_LEDGER_CONFLICT", subj_key),
                        category="gender",
                        severity="error",
                        rule_code="GENDER_FACT_LEDGER_CONFLICT",
                        title=f"Cross-chapter gender flip for '{f_m.subject_name}'",
                        description=(
                            f"'{f_m.subject_name}' is recorded as male in Chapter {f_m.chapter_number} "
                            f"and female in Chapter {f_f.chapter_number}."
                        ),
                        character_id=f_m.subject_character_id,
                        chapter_id=f_f.chapter_id,
                        chapter_number=f_f.chapter_number,
                        segment_id=f_f.segment_id,
                        evidence_json=[
                            {
                                "chapter_id": f_m.chapter_id,
                                "chapter_number": f_m.chapter_number,
                                "label": f"Ch. {f_m.chapter_number}: male",
                                "text": f_m.evidence_quote or f"{f_m.subject_name} is male",
                            },
                            {
                                "chapter_id": f_f.chapter_id,
                                "chapter_number": f_f.chapter_number,
                                "label": f"Ch. {f_f.chapter_number}: female",
                                "text": f_f.evidence_quote or f"{f_f.subject_name} is female",
                            },
                        ],
                        suggested_action_json={
                            "type": "manual_review",
                            "label": f"Review Ch. {f_f.chapter_number}",
                            "params": {"chapter_id": f_f.chapter_id, "segment_id": f_f.segment_id},
                        },
                        needs_llm_verification=True,
                    )
                )

        # Check deceased character speaking in a later chapter
        for subj_key, s_facts in status_facts_by_subj.items():
            dead_fact = next(
                (f for f in s_facts if f.object_value.strip().lower() in ("deceased", "dead")), None
            )
            alive_after = next(
                (
                    f
                    for f in s_facts
                    if f.object_value.strip().lower() == "alive"
                    and dead_fact is not None
                    and f.chapter_number > dead_fact.chapter_number
                ),
                None,
            )
            if dead_fact and alive_after:
                issues.append(
                    DetectedIssueCandidate(
                        fingerprint=make_fingerprint(
                            "REL_STATUS_CONFLICT",
                            subj_key,
                            dead_fact.chapter_number,
                            alive_after.chapter_number,
                        ),
                        category="relationship",
                        severity="info",
                        rule_code="REL_STATUS_CONFLICT",
                        title=f"'{dead_fact.subject_name}' marked deceased in Ch. {dead_fact.chapter_number} but alive in Ch. {alive_after.chapter_number}",
                        description=(
                            f"Fact ledger recorded '{dead_fact.subject_name}' as deceased in Chapter {dead_fact.chapter_number}, "
                            f"then alive in Chapter {alive_after.chapter_number}. Verify whether this is a flashback/resurrection."
                        ),
                        character_id=dead_fact.subject_character_id,
                        chapter_id=alive_after.chapter_id,
                        chapter_number=alive_after.chapter_number,
                        evidence_json=[
                            {
                                "chapter_id": dead_fact.chapter_id,
                                "chapter_number": dead_fact.chapter_number,
                                "label": f"Ch. {dead_fact.chapter_number}: deceased",
                                "text": dead_fact.evidence_quote or "Marked deceased",
                            },
                            {
                                "chapter_id": alive_after.chapter_id,
                                "chapter_number": alive_after.chapter_number,
                                "label": f"Ch. {alive_after.chapter_number}: alive",
                                "text": alive_after.evidence_quote or "Recorded alive",
                            },
                        ],
                        suggested_action_json={
                            "type": "manual_review",
                            "label": f"Inspect Ch. {alive_after.chapter_number}",
                            "params": {
                                "chapter_id": alive_after.chapter_id,
                                "segment_id": alive_after.segment_id,
                            },
                        },
                        needs_llm_verification=True,
                    )
                )

        return issues

    @classmethod
    async def adjudicate_issues(
        cls,
        *,
        candidates: list[DetectedIssueCandidate],
        max_items: int = 80,
        batch_size: int = 6,
        cancel_check: Callable[[], bool] | None = None,
        progress_cb: Callable[[int, str, str], None] | None = None,
    ) -> dict[str, Any]:
        """Tier 2: Verify ambiguous Tier 1 flags with compact LLM evidence packets."""
        usage_total = {
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
            "cached_tokens": 0,
            "adjudicated_count": 0,
        }
        if not settings.DEEPSEEK_API_KEY:
            logger.info("Skipping Tier 2 continuity adjudication: DEEPSEEK_API_KEY not configured.")
            usage_total["estimated_cost_usd"] = 0.0
            return usage_total

        targets = [c for c in candidates if c.needs_llm_verification][:max_items]
        if not targets:
            usage_total["estimated_cost_usd"] = 0.0
            return usage_total

        by_fp = {c.fingerprint: c for c in targets}
        batches = [targets[i : i + batch_size] for i in range(0, len(targets), batch_size)]

        for b_idx, batch in enumerate(batches):
            if cancel_check and cancel_check():
                break
            if progress_cb:
                pct = 72 + int(22 * (b_idx / max(1, len(batches))))
                progress_cb(
                    pct,
                    "adjudicating",
                    f"AI-verifying flagged issues ({b_idx * batch_size + 1}-{min(len(targets), (b_idx + 1) * batch_size)} of {len(targets)})...",
                )

            payload_items = [
                {
                    "issue_id": item.fingerprint,
                    "category": item.category,
                    "rule_code": item.rule_code,
                    "title": item.title,
                    "description": item.description,
                    "evidence": item.evidence_json[:3],
                }
                for item in batch
            ]
            try:
                parsed, usage = await StructuredLLMClient.complete_json(
                    system_prompt=ADJUDICATION_SYSTEM_PROMPT,
                    user_payload={"issues": payload_items},
                    response_model=LLMAdjudicationBatchSchema,
                    temperature=0.1,
                    max_tokens=2048,
                )
                for k in ("prompt_tokens", "completion_tokens", "total_tokens", "cached_tokens"):
                    usage_total[k] += int(usage.get(k) or 0)

                for dec in parsed.decisions:
                    cand = by_fp.get(dec.issue_id)
                    if not cand:
                        continue
                    cand.llm_verdict = dec.verdict
                    cand.llm_confidence = round(float(dec.confidence), 3)
                    cand.llm_rationale = dec.rationale
                    usage_total["adjudicated_count"] += 1

                    # Downgrade high-confidence false positives / plot events to info
                    if dec.verdict in ("false_positive", "plot_event") and dec.confidence >= 0.8:
                        cand.severity = "info"
                    elif dec.verdict == "confirmed":
                        if dec.suggested_speaker and cand.segment_id:
                            cand.suggested_action_json = {
                                "type": "reassign_segment_speaker",
                                "label": f"Reassign speaker to '{dec.suggested_speaker}'",
                                "params": {
                                    "segment_id": cand.segment_id,
                                    "speaker": dec.suggested_speaker,
                                },
                            }
                        elif (
                            dec.suggested_gender and cand.character_id and cand.category == "gender"
                        ):
                            cand.suggested_action_json = {
                                "type": "update_character_gender",
                                "label": f"Update gender to '{dec.suggested_gender}'",
                                "params": {
                                    "character_id": cand.character_id,
                                    "gender": dec.suggested_gender,
                                },
                            }
            except Exception as exc:
                logger.warning(
                    "Tier 2 adjudication batch %d failed (continuing gracefully): %s", b_idx, exc
                )

        usage_total["estimated_cost_usd"] = estimate_llm_cost_usd(usage_total)
        return usage_total

    @classmethod
    async def extract_facts_for_chapter(
        cls,
        *,
        project_id: str,
        chapter: ChapterModel,
        segments: list[ScriptSegmentModel],
        characters: list[CharacterModel],
        db: AsyncSession,
        source: str = "llm_deep",
        replace_existing: bool = False,
    ) -> tuple[int, dict[str, int]]:
        """Tier 3: Extract compact continuity facts for a single chapter into `continuity_facts`."""
        empty_usage = {
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
            "cached_tokens": 0,
        }
        if not settings.DEEPSEEK_API_KEY or not segments:
            return 0, empty_usage

        if replace_existing:
            await db.execute(
                delete(ContinuityFactModel).where(
                    ContinuityFactModel.project_id == project_id,
                    ContinuityFactModel.chapter_id == chapter.id,
                    ContinuityFactModel.source == source,
                )
            )

        char_by_lower: dict[str, CharacterModel] = {}
        roster_names: list[str] = []
        for c in characters:
            if c.is_system or c.is_general:
                continue
            roster_names.append(c.name)
            char_by_lower[c.name.strip().lower()] = c
            for alias in c.aliases or []:
                if alias and alias.strip():
                    char_by_lower.setdefault(alias.strip().lower(), c)

        # Build compact transcript bounded to ~12,000 chars (~3,000 tokens) per chapter
        lines: list[str] = []
        total_chars = 0
        for seg in segments:
            prefix = f"[{seg.speaker}] " if seg.is_dialogue and seg.speaker else ""
            line = f"{prefix}{seg.text}".strip()
            if not line:
                continue
            if total_chars + len(line) > 12_000:
                break
            lines.append(line)
            total_chars += len(line)

        if not lines:
            return 0, empty_usage

        parsed, usage = await StructuredLLMClient.complete_json(
            system_prompt=FACT_EXTRACTION_SYSTEM_PROMPT,
            user_payload={
                "chapter_number": chapter.chapter_number,
                "chapter_title": chapter.title,
                "known_characters": roster_names[:80],
                "chapter_text": "\n".join(lines),
            },
            response_model=LLMChapterFactDeltaSchema,
            temperature=0.1,
            max_tokens=1500,
        )

        created = 0
        for item in parsed.facts[:15]:
            subj_char = char_by_lower.get(item.subject_name.strip().lower())
            obj_char = (
                char_by_lower.get(item.object_value.strip().lower())
                if item.fact_type in ("relationship", "alias")
                else None
            )
            db.add(
                ContinuityFactModel(
                    project_id=project_id,
                    subject_character_id=subj_char.id if subj_char else None,
                    subject_name=subj_char.name if subj_char else item.subject_name.strip(),
                    fact_type=item.fact_type,
                    predicate=item.predicate.strip().lower().replace(" ", "_"),
                    object_value=obj_char.name if obj_char else item.object_value.strip(),
                    object_character_id=obj_char.id if obj_char else None,
                    chapter_id=chapter.id,
                    chapter_number=chapter.chapter_number,
                    evidence_quote=item.evidence_quote,
                    source=source,
                    confidence=float(item.confidence),
                )
            )
            created += 1

        await db.flush()
        return created, usage

    @classmethod
    async def extract_project_facts(
        cls,
        *,
        project_id: str,
        db: AsyncSession,
        chapter_start: int | None = None,
        chapter_end: int | None = None,
        force_refresh: bool = False,
        cancel_check: Callable[[], bool] | None = None,
        progress_cb: Callable[[int, str, str], None] | None = None,
    ) -> dict[str, Any]:
        """Run Tier 3 fact extraction across chapters in bounded concurrency."""
        usage_total = {
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
            "cached_tokens": 0,
            "chapters_extracted": 0,
        }
        if not settings.DEEPSEEK_API_KEY:
            usage_total["estimated_cost_usd"] = 0.0
            return usage_total

        characters = await CharacterService.get_project_characters(project_id, db)
        ch_stmt = (
            select(ChapterModel)
            .where(ChapterModel.project_id == project_id)
            .order_by(ChapterModel.order_index.asc(), ChapterModel.chapter_number.asc())
        )
        if chapter_start is not None:
            ch_stmt = ch_stmt.where(ChapterModel.chapter_number >= chapter_start)
        if chapter_end is not None:
            ch_stmt = ch_stmt.where(ChapterModel.chapter_number <= chapter_end)
        chapters = list((await db.execute(ch_stmt)).scalars().all())
        if not chapters:
            usage_total["estimated_cost_usd"] = 0.0
            return usage_total

        existing_ch_ids: set[str] = set()
        if not force_refresh:
            ex_stmt = (
                select(ContinuityFactModel.chapter_id)
                .where(ContinuityFactModel.project_id == project_id)
                .distinct()
            )
            existing_ch_ids = {cid for cid in (await db.execute(ex_stmt)).scalars().all() if cid}

        pending_chapters = [ch for ch in chapters if force_refresh or ch.id not in existing_ch_ids]
        if not pending_chapters:
            usage_total["estimated_cost_usd"] = 0.0
            return usage_total

        for idx, ch in enumerate(pending_chapters):
            if cancel_check and cancel_check():
                break
            if progress_cb:
                pct = 10 + int(45 * (idx / max(1, len(pending_chapters))))
                progress_cb(
                    pct,
                    "extracting_facts",
                    f"Extracting continuity facts: Chapter {ch.chapter_number} ({idx + 1}/{len(pending_chapters)})...",
                )
            seg_stmt = (
                select(ScriptSegmentModel)
                .where(ScriptSegmentModel.chapter_id == ch.id)
                .order_by(ScriptSegmentModel.order_index.asc())
            )
            segs = list((await db.execute(seg_stmt)).scalars().all())
            try:
                _, usage = await cls.extract_facts_for_chapter(
                    project_id=project_id,
                    chapter=ch,
                    segments=segs,
                    characters=characters,
                    db=db,
                    source="llm_deep",
                    replace_existing=force_refresh,
                )
                for k in ("prompt_tokens", "completion_tokens", "total_tokens", "cached_tokens"):
                    usage_total[k] += int(usage.get(k) or 0)
                usage_total["chapters_extracted"] += 1
            except Exception as exc:
                logger.warning("Fact extraction failed on chapter %s: %s", ch.chapter_number, exc)
            await asyncio.sleep(0)

        await db.commit()
        usage_total["estimated_cost_usd"] = estimate_llm_cost_usd(usage_total)
        return usage_total
