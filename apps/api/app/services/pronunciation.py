import re
import uuid

from app.models.chapter import ChapterModel, ScriptSegmentModel
from app.models.pronunciation import PronunciationRuleModel
from app.schemas.pronunciation import (
    PronunciationFindRequestSchema,
    PronunciationOccurrenceSchema,
    PronunciationRuleCreateSchema,
)
from novelova_core.exceptions import NotFoundError
from novelova_core.logging import setup_logger
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

logger = setup_logger("novelova.pronunciation")

# Inline per-occurrence override syntax: e.g. "read{red}" or "tear{tare}"
# Allows resolving English heteronyms cleanly on a single word without mutating global rules.
INLINE_PRONUNCIATION_RE = re.compile(r"\b([A-Za-z0-9']+)\{([A-Za-z0-9 '\-]+)\}")
_CMU_TOKEN_RE = re.compile(r"<[^|>\n]+\|[^>\n]+>")

# Empirically verified Kokoro-82M mispronunciation fixes (from ScriptSpectre, CC0-1.0)
KOKORO_PRONUNCIATION_FIXES: tuple[tuple[str, str], ...] = (
    ("amuse", "a muse"),
    ("cursed", "curst"),
    ("eons", "eeons"),
    ("prophesy", "prophesee"),
    ("prophesies", "prophesees"),
    ("ragged", "raggid"),
    ("samurai", "samoorye"),
    ("samurais", "samooryes"),
    ("aye", "eye"),
    ("ye", "yee"),
)

# Opt-in Fiction / Fantasy / Sci-Fi / Noir pronunciation starter pack (from ScriptSpectre, CC0-1.0).
# Excludes ambiguous heteronyms (read/tear/wind/dove) which are best handled via inline {phonetic} overrides.
FICTION_STARTER_PACK: tuple[tuple[str, str], ...] = (
    ("algae", "algee"),
    ("arboretum", "arbor'ee'tum"),
    ("bas relief", "bah relief"),
    ("bogeyman", "booggie man"),
    ("bogeymen", "booggie men"),
    ("buffet", "buffay"),
    ("buffets", "buffays"),
    ("charade", "shahraide"),
    ("charades", "shahraides"),
    ("cloche", "clohsh"),
    ("coup", "coo"),
    ("derringer", "derrinjer"),
    ("derringers", "derrinjers"),
    ("en garde", "on guard"),
    ("en masse", "on masse"),
    ("fillet", "fillay"),
    ("fillets", "fillays"),
    ("filleting", "fillaying"),
    ("gaijin", "guyjeen"),
    ("gnomish", "gnome'ish"),
    ("golem", "gohlem"),
    ("golems", "gohlems"),
    ("gravitas", "grav'ih'tass"),
    ("kraken", "crackin"),
    ("macabre", "muh cob"),
    ("manga", "monga"),
    ("mannequin", "mannekin"),
    ("mannequins", "mannekins"),
    ("orichalcum", "oricalcum"),
    ("penchant", "penshant"),
    ("phlogiston", "flowjiston"),
    ("plie", "plea eh"),
    ("plies", "plea ehs"),
    ("prophesied", "prophess eyed"),
    ("rabid", "rabbid"),
    ("regicide", "rejjicide"),
    ("reneged", "ree'negged"),
    ("rune", "roone"),
    ("runes", "roones"),
    ("ruse", "ruze"),
    ("scythe", "scy'th"),
    ("siccing", "sicking"),
    ("tarry", "taree"),
    ("topiary", "tope'ee'airy"),
    ("vizier", "vizeer"),
    ("wakizashi", "wockee'zashee"),
    ("wakizashis", "wockee'zashees"),
)


class PronunciationService:
    @classmethod
    async def find_occurrences(
        cls,
        project_id: str,
        dto: PronunciationFindRequestSchema,
        db: AsyncSession,
    ) -> list[PronunciationOccurrenceSchema]:
        """
        Scan manuscript segments for occurrences of a word or phrase,
        producing before/after previews for the Pronunciation configuration modal.
        """
        word_clean = dto.word.strip() if dto.word else ""
        if not word_clean:
            return []

        stmt = (
            select(ScriptSegmentModel, ChapterModel)
            .join(ChapterModel, ScriptSegmentModel.chapter_id == ChapterModel.id)
            .where(ChapterModel.project_id == project_id)
        )
        if dto.scope and dto.scope != "entire_manuscript":
            stmt = stmt.where(ChapterModel.id == dto.scope)

        if dto.match_case:
            stmt = stmt.where(ScriptSegmentModel.text.contains(word_clean))
        else:
            stmt = stmt.where(ScriptSegmentModel.text.ilike(f"%{word_clean}%"))

        stmt = stmt.order_by(ChapterModel.chapter_number, ScriptSegmentModel.order_index).limit(300)

        result = await db.execute(stmt)
        rows = result.all()

        flags = 0 if dto.match_case else re.IGNORECASE
        pattern = re.compile(rf"\b{re.escape(dto.word)}\b", flags=flags)

        occurrences: list[PronunciationOccurrenceSchema] = []
        for segment, chapter in rows:
            if pattern.search(segment.text):
                # Target word bolded in current text
                current_highlighted = pattern.sub(
                    lambda m: f"**{m.group(0)}**", segment.text
                )
                # Preview text with replacement substituted
                preview_replaced = pattern.sub(dto.replacement or dto.word, segment.text)

                occurrences.append(
                    PronunciationOccurrenceSchema(
                        chapter_id=chapter.id,
                        chapter_number=chapter.chapter_number,
                        chapter_title=chapter.title,
                        segment_id=segment.id,
                        current_text=current_highlighted,
                        preview_text=preview_replaced,
                        is_included=True,
                    )
                )

        return occurrences

    @classmethod
    async def create_rule(
        cls,
        project_id: str,
        dto: PronunciationRuleCreateSchema,
        db: AsyncSession,
    ) -> PronunciationRuleModel:
        """Create or replace a pronunciation override rule for a project."""
        # Check if identical phrase rule already exists
        stmt = select(PronunciationRuleModel).where(
            PronunciationRuleModel.project_id == project_id,
            PronunciationRuleModel.phrase == dto.phrase,
        )
        existing = (await db.execute(stmt)).scalar_one_or_none()

        find_req = PronunciationFindRequestSchema(
            word=dto.phrase,
            replacement=dto.replacement,
            match_case=dto.match_case,
            scope=dto.scope,
        )
        occurrences = await cls.find_occurrences(project_id, find_req, db)
        count = len(occurrences)

        if existing:
            existing.replacement = dto.replacement
            existing.match_case = dto.match_case
            existing.scope = dto.scope
            existing.occurrences_count = count
            existing.excluded_segment_ids = dto.excluded_segment_ids
            existing.is_active = True
            await db.commit()
            await db.refresh(existing)
            return existing

        rule = PronunciationRuleModel(
            id=str(uuid.uuid4()),
            project_id=project_id,
            phrase=dto.phrase,
            replacement=dto.replacement,
            match_case=dto.match_case,
            scope=dto.scope,
            occurrences_count=count,
            excluded_segment_ids=dto.excluded_segment_ids,
            is_active=True,
        )
        db.add(rule)
        await db.commit()
        await db.refresh(rule)
        return rule

    @classmethod
    async def get_project_rules(
        cls,
        project_id: str,
        db: AsyncSession,
    ) -> list[PronunciationRuleModel]:
        """Fetch all pronunciation override rules for a project."""
        stmt = (
            select(PronunciationRuleModel)
            .where(PronunciationRuleModel.project_id == project_id)
            .order_by(PronunciationRuleModel.created_at.desc())
        )
        result = await db.execute(stmt)
        return list(result.scalars().all())

    @classmethod
    async def delete_rule(
        cls,
        project_id: str,
        rule_id: str,
        db: AsyncSession,
    ) -> None:
        """Delete a pronunciation override rule."""
        rule = await db.get(PronunciationRuleModel, rule_id)
        if not rule or rule.project_id != project_id:
            raise NotFoundError(f"Pronunciation rule '{rule_id}' not found")
        await db.delete(rule)
        await db.commit()

    @staticmethod
    def strip_inline_overrides(text: str) -> str:
        """Strip inline `word{phonetic}` annotations back to readable `word` for display or transcripts."""
        if not text or "{" not in text:
            return text
        return INLINE_PRONUNCIATION_RE.sub(r"\1", text)

    @staticmethod
    def apply_kokoro_fixes(text: str) -> str:
        """Apply empirically verified Kokoro-82M micro-pronunciation fixes without touching CMU tokens."""
        if not text:
            return text
        protected: dict[str, str] = {}

        def _protect(m: re.Match[str]) -> str:
            key = f"__KFIX_{len(protected)}__"
            protected[key] = m.group(0)
            return key

        out = _CMU_TOKEN_RE.sub(_protect, text)
        for word, repl in KOKORO_PRONUNCIATION_FIXES:
            out = re.sub(rf"\b{re.escape(word)}\b", repl, out, flags=re.IGNORECASE)
        for key, val in protected.items():
            out = out.replace(key, val)
        return out

    @classmethod
    async def seed_fiction_starter_pack(
        cls,
        project_id: str,
        db: AsyncSession,
    ) -> list[PronunciationRuleModel]:
        """
        Opt-in helper: seed curated CC0 fiction/fantasy/sci-fi pronunciation rules into a project,
        skipping any phrase that already has a rule in the project.
        """
        existing_rules = await cls.get_project_rules(project_id, db)
        existing_phrases = {r.phrase.strip().lower() for r in existing_rules}

        created: list[PronunciationRuleModel] = []
        for phrase, replacement in FICTION_STARTER_PACK:
            if phrase.lower() in existing_phrases:
                continue
            rule = PronunciationRuleModel(
                id=str(uuid.uuid4()),
                project_id=project_id,
                phrase=phrase,
                replacement=replacement,
                match_case=False,
                scope="project",
                occurrences_count=0,
                excluded_segment_ids=[],
                is_active=True,
            )
            db.add(rule)
            created.append(rule)
            existing_phrases.add(phrase.lower())

        if created:
            await db.commit()
            for r in created:
                await db.refresh(r)
        return created

    @staticmethod
    def apply_rules_to_text(
        text: str,
        rules: list[PronunciationRuleModel],
        segment_id: str | None = None,
        chapter_id: str | None = None,
    ) -> str:
        """
        Apply inline `word{phonetic}` overrides and active pronunciation rules non-destructively
        in-memory for audio generation. Visible manuscript text in the database remains untouched.

        Ordering & safety guarantees:
        1. Existing `<word|CMU_PHONEMES>` tokens are protected from modification.
        2. Explicit inline `word{phonetic}` overrides are resolved first and protected from global rules.
        3. Project/chapter rules run in deterministic priority order:
           longest phrase first -> case-sensitive (proper nouns) before case-insensitive -> alphabetical.
        4. Each substituted span is protected so later rules never clobber or double-substitute earlier matches.
        """
        if not text:
            return text

        from functools import lru_cache

        @lru_cache(maxsize=512)
        def _compile_rule_pattern(phrase: str, match_case: bool) -> re.Pattern[str]:
            flags = 0 if match_case else re.IGNORECASE
            return re.compile(rf"\b{re.escape(phrase)}\b", flags=flags)

        protected: dict[str, str] = {}

        def _stash(val: str) -> str:
            key = f"__PRON_{len(protected)}__"
            protected[key] = val
            return key

        # 1. Protect existing CMU phoneme tokens
        result = _CMU_TOKEN_RE.sub(lambda m: _stash(m.group(0)), text)

        # 2. Resolve inline per-occurrence overrides (`read{red}` -> `red`) and protect them
        if "{" in result:
            result = INLINE_PRONUNCIATION_RE.sub(lambda m: _stash(m.group(2)), result)

        # 3. Filter and deterministically sort active rules (longest first, case-sensitive first)
        eligible = [
            rule
            for rule in rules
            if rule.is_active
            and not (chapter_id and rule.scope and rule.scope not in ("project", "global", chapter_id))
            and not (segment_id and segment_id in (rule.excluded_segment_ids or ()))
            and rule.phrase
        ]
        eligible.sort(
            key=lambda r: (-len(r.phrase), not bool(r.match_case), r.phrase.lower()),
        )

        # 4. Apply each rule while protecting its replacement from downstream clobbering
        for rule in eligible:
            pattern = _compile_rule_pattern(rule.phrase, bool(rule.match_case))
            replacement = rule.replacement
            result = pattern.sub(lambda _, r=replacement: _stash(r), result)

        # 5. Restore all protected spans
        for key, val in protected.items():
            result = result.replace(key, val)

        return result
