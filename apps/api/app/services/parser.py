import html
import io
import re
import uuid
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import inflect
from app.models.project import ProjectModel
from app.schemas.chapter import ParseOptionsSchema
from novelova_core.exceptions import ValidationError
from novelova_core.linguistics import (
    SPEECH_VERBS,
    is_invalid_character_name,
)
from novelova_core.logging import setup_logger

logger = setup_logger("novelova.parser")

WORDS_PER_MINUTE = 145

_inflect_engine = inflect.engine()

_VOLUME_PREFIX_SRC = (
    r"(?:(?:\[|【|\()?\s*"
    r"(?:(?:volume|vol\.?|book|bk\.?|part|pt\.?|arc|season)\s*(?:\d+|[IVXLCDM]+)|v\.?\s*\d+)"
    r"\s*(?:\]|】|\))?\s*"
    r"(?:[:.\-–—,/|]\s*|\s+))"
)

STRIP_VOLUME_PREFIX_RE = re.compile(
    r"^\s*"
    + _VOLUME_PREFIX_SRC
    + r"(?=(?:\[|【|\()?\s*(?:chapter|ch\.?|episode|ep\.?|prologue|epilogue|interlude|side\s+story|extra|afterword)\b)",
    re.IGNORECASE,
)

PROTECTED_NUMBER_RE = re.compile(
    r"(?:^[ \t]*(?:[#=\-~*_]{1,6}\s*)?(?:"
    + _VOLUME_PREFIX_SRC
    + r")?(?:Chapter\b|Ch\.?(?:\s|\d)|Episode\b|Ep\.?(?:\s|\d)|Prologue\b|Epilogue\b|Side\s+Story\b)[^\n]*|"  # chapter heading lines
    r"\[\d+\]|"  # bracketed footnote markers like [1], [2]
    r"\b\d{1,2}[/-]\d{1,2}[/-]\d{2,4}\b|"  # dates like 12/04/2024
    r"[$€£]\s?\d[\d,]*(?:\.\d+)?|"  # currencies with symbol
    r"\b\d[\d,]*(?:\.\d+)?\s?(?:USD|EUR|GBP)\b|"  # currencies with code
    r"\b(?:1\d{3}|20\d{2}|21\d{2})\b|"  # 4-digit years like 1998, 2024
    r"\b\d+(?:\.\d+)?\s*[-–—]\s*\d+(?:\.\d+)?\b|"  # numeric ranges
    r"\b\d+(?:\.\d+)?\s*(?:km|cm|mm|kg|mg|m|ft|mph|kph|Hz|kHz|MHz|GHz)\b|"  # measurements
    r"\b(?:Chapter|Section|Book|Volume|Part|Side\s+Story)\s+\d+\b)",  # chapter & section references
    re.IGNORECASE | re.MULTILINE,
)
UNAMBIGUOUS_NUMBER_RE = re.compile(
    r"(?<![\w\]])(-?\d{1,3}(?:,\d{3})+(?:\.\d+)?|-?\d+(?:\.\d+)?)(?![\w\[])"
)

# Reverential / deity pronouns wrapped in quotation marks (e.g. "He", "His", "Him", "They" in LOTM / fantasy)
DEITY_PRONOUNS: frozenset[str] = frozenset(
    {
        "he",
        "his",
        "him",
        "himself",
        "she",
        "her",
        "hers",
        "herself",
        "they",
        "them",
        "their",
        "theirs",
        "themselves",
    }
)

SENTENCE_BOUNDARY = re.compile(
    r"(?<=[.!?])(?P<closing>[\"'\u201d\u2019\]\)]*)\s+(?=[A-Z0-9\u201c\"'\[(])"
)
NON_TERMINAL_ABBREVIATIONS = frozenset(
    {"dr.", "mr.", "mrs.", "ms.", "st.", "vs.", "etc.", "e.g.", "i.e."}
)
LIGATURE_MAP = {
    "\ufb00": "ff",
    "\ufb01": "fi",
    "\ufb02": "fl",
    "\ufb03": "ffi",
    "\ufb04": "ffl",
    "\ufb05": "ft",
    "\ufb06": "st",
}
LIGATURE_TRANS = str.maketrans(LIGATURE_MAP)

QUOTE_SPAN_RE = re.compile(
    r"("
    r"\[[^\]\n]+\]|"
    r"【[^】\n]+】|"
    r"「[^」\n]+」|"
    r"『[^』\n]+』|"
    r"(?:“['\"]?|\"['\"]?)[^\u201d\"\n]+?(?:['\"]?”|['\"]?\")|"
    r"(?<!\w)[‘'\u2018][^'’\u2018\u2019\n]+?[’'\u2019](?!\w)"
    r")"
)

SCENE_BREAK_RE = re.compile(
    r"^(?:"
    r"(?:\*\s*){1,10}\*?|"  # * or * * * or *** or *****
    r"(?:•\s*){1,10}•?|"  # • or • • • or ••••••
    r"(?:·\s*){1,10}·?|"  # · or · · ·
    r"(?:[—–\-]\s*){2,10}[—–\-]?|"  # ---, ——, ——-, ———-, - - -
    r"(?:_\s*){2,10}_?|"  # ___
    r"(?:~\s*){2,10}~?"  # ~~~
    r")$"
)

DASH_DIALOGUE_PREFIX_RE = re.compile(r"^[─—–\-]\s*(?=[A-Za-z0-9\u2026\.\'\"‘“\[\?])")
NARRATIVE_TRANSITION_PREFIX_RE = re.compile(
    r"^[─—–\-]\s*(?:At that moment|Immediately after|Right after|At the same time|Meanwhile)\b",
    re.IGNORECASE,
)

SYSTEM_PROMPT_RE = re.compile(
    r"^(?:\[|【)\s*(?:"
    r"System|Status|Notice|Alert|Skill|Quest|Warning|Notification|"
    r"Attribute|Level\s*Up|Item|Inventory|Reward|Passive|Active|Title|Buff|Debuff|Mission|"
    r"Goal|Top\s*Survival\s*Goal|Side\s*Quest|Mana|HP|MP|EXP|Aptitude|Trait|Traits|Personality|"
    r"Rating|Class|Effects?|Category|Disposition|Job|Initial\s*(?:Job|MP)|Rank|Tier|"
    r"Characteristic|Description|Store\s*currency|Special\s*Effects?|Achievement|"
    r"Name\s*:|"
    r"(?:Magic|Life|Combat|Alchemy)\s+Skills?\s+Details|"
    r"Newly\s+(?:Crafted|Made|Finished|Acquired)\s+[^\n\]]+|"
    r"Production\s+completed|"
    r"(?:Production|Cooking|Crafting)\s+skills?\s+have\s+increased|"
    r"Spirit\s+contract\s+slots?\s+have\s+opened|"
    r"You\s+have\s+(?:acquired|defeated|slain|killed|offered|received|mastered|achieved|been\s+(?:inflicted|bestowed|chosen)|failed)|"
    r"Your\s+(?:shadow|Aspect|Memory|Flaw|trial|nightmare|score|status)|"
    r"\.\.\.\s*(?:You\s+have|Your\s+shadow|received\s+a\s+Memory)|"
    r"Child\s+of\s+Shadows|Shadow\s+God|(?:He\s+sends\s+a\s+)?blessing|Final\s+appraisal|Prepare\s+for\s+appraisal|"
    r"The\s+(?:First|\w+)\s+Seal\s+is\s+broken|Awakening\s+(?:dormant|Aspect)|New\s+Aspect\s+acquired|"
    r"Wake\s+up,\s+[A-Za-z]+!\s+Your\s+nightmare|"
    r"The\s+gods\s+are\s+dead|"
    r"You(?:\s+soul|\'re|\s+are)\s+(?:a\s+temple\s+slave|bears?\s+the\s+mark)|"
    r"Spell|Nightmare\s+Spell|Aspirant|Dreamer|"
    r"True\s*Name|(?:Dormant\s+)?Aspect(?:\s+Rank|\s+Name|\s+Ability|\s+Description)?|Flaw(?:\s+Description)?|"
    r"Soul\s+Core|Shadow\s+Core|Memory(?:\s+Description)?|Echo(?:\s+Description)?|Enchantment(?:\s+Description)?|"
    r"(?:Low|Mid|High)-ranking\s+(?:fire|water|wind|earth|spirit)[^\]\n]*has\s+taken|"
    r"Abnormal\s+Condition\s*:|"
    r"(?:Spirit-type\s+magic|Elemental\s+Magic|Magic\s+Engineering|Magic\s+Power\s+Resonance|Spiritual\s+Resonance|Spiritual\s+Understanding)(?:’s|\x27s)?\s+[^\n\]]*(?:proficiency|level)\s+has\s+increased|"
    r"Succeeded\s+in\s+mastering\s+a\s+skill|"
    r"Magically\s+Engineered\s+Item|"
    r"<?Advanced\s+Production\s+Technique\s+Slot\s*:|"
    r"[^\n\]]+\((?:Common|Rare|Unique|Legendary|Mythic)\)"
    r")(?:\s*[,:\s\n.!\-—–]|[\]】]|$)",
    re.IGNORECASE,
)

GAME_STAT_LINE_RE = re.compile(
    r"^(?:"
    r"[◆■★▲▼●○◈◇▶▷►◄◦‣]\s*"
    r"|[•]\s*[A-Za-z가-힣0-9\s]{1,30}\s*[:：]"
    r"|[┏┣┗┌├└┃━╔╠╚║═┠┨┬┴┼┐┘]\s*"
    r"|│\s*[A-Za-z0-9◆■★▲▼]"
    r"|[─━═]{2,}\s*$"
    r"|:\s*[A-Za-z0-9]"
    r"|[─\-_=~*#]{2,}\s*[「『][^」』\n]+[」』]\s*[─\-_=~*#]{2,}\s*$"
    r"|(?:Name|User|Race|True\s*Name|Rank|Class|Main\s+Class|Sub\s*Class|Soul\s*Core|Shadow\s*Core|Memories|Memory|Echoes|Echo|"
    r"Attributes?|Aspect(?:\s+Rank|\s+Name|\s+Ability|\s+Description)?|Flaw(?:\s+Description)?|"
    r"(?:Attribute|Memory|Echo|Aspect|Flaw|Enchantment)\s+Description|"
    r"Level|HP|MP|MC|SP|EXP|Health|Energy(?:\s+Rank)?|Power\s+(?:Output|Level)|Damage|Duration|Weight|Length|"
    r"Fire\s+Rate|Cooldown|Usages?|Type|Grade|Grading|Remarks?|Note|Tip|"
    r"Mission\s+(?:Introduction|Requirements?|Details|Objective|Target)|"
    r"Trigger\s+Condition|Completion\s+Condition|Failure\s+Penalty|Time\s+Limit|"
    r"Reward|Bonus\s+Reward|Free\s+Attribute\s+Points|Additional\s+(?:Effect|Ability)|"
    r"Extra\s+(?:Requirement|Effect(?:\s+[IVX0-9]+)?)|Specialty|Talent|Blueprint|Equipment|Machinery\s+Affinity|"
    r"Strength|Agility|Vitality|Stamina|Defence|Defense|Charm|Perception"
    r")\s*[:：]\s*"
    r"|(?:HP|MP|MC|SP|EXP|Level)\s+\d+(?:\s*/\s*\d+)?\s*$"
    r"|[\[<【]\s*(?:Name|User|Race|Rank|Class|Level|HP|MP|MC|SP|EXP|Strength|Agility|Vitality|Stamina|Defence|Defense|Charm|Perception|"
    r"Skills?|Shop|Main\s*Quest|Daily\s*Quest|Optional\s*Quest|Quest|Reward|All\s+stats"
    r")(?:\s*[:：+\-]|\s+\d|\s*[\]>】])"
    r"|[\[<【]\s*(?:[+\-]?\d+\s*/\s*\d+|[+\-]\d+)\s*(?:HP|MP|MC|SP|EXP|Slots?)?\s*[\]>】]"
    r")",
    re.IGNORECASE,
)

# Standalone LitRPG system notification phrases inside [...] or <...> that may contain
# pronouns ("you", "your") or end in a period, distinguishing them from conversational telepathy.
LITRPG_NOTIFICATION_RE = re.compile(
    r"(?:"
    r"\b(?:Congratulations|New\s+(?:skill|quest|title|ability|item|mission|evolution)|"
    r"Quest\s+(?:failed|complete|completed|updated|accepted|granted)|"
    r"(?:Daily|Main|Optional|Side|Sub|Hidden)\s+Quest|"
    r"Option\s+\d+\s*:|"
    r"First\s+time\s+(?:killing|defeating|slaying|using|entering|unlocking)|"
    r"All\s+(?:current\s+)?stats|Points\s+have\s+been\s+placed|"
    r"Would\s+you\s+like\s+to\b|"
    r"You\s+(?:are\s+being\s+hit|are\s+affected|are\s+now|may\s+now|have\s+(?:reached|entered|successfully|done|unlocked|leveled|levelled|gained|lost|consumed|upgraded|completed|been\b)|will\s+no\s+longer|can\s+now)|"
    r"Please\s+(?:select|choose|meet|note)|"
    r"the\s+system\s+is|allows?\s+the\s+user\s+to|"
    r"has\s+been\s+(?:activated|deactivated|equipped|unequipped|granted|unlocked|detected|completed|consumed|upgraded|restored|halved|doubled|rewarded|added|removed|created|destroyed|received|stunned|poisoned|paralyzed|cursed|healed|killed|slain|defeated|used|broken|absorbed|formed)|"
    r"have\s+been\s+(?:activated|equipped|granted|unlocked|halved|doubled|restored|added|placed|rewarded|used|consumed)|"
    r"is\s+now\s+(?:in\s+progress|available|unlocked|active|complete)|"
    r"are\s+now\s+(?:available|unlocked|active)|"
    r"will\s+now\s+(?:begin|be\s+given|start|commence|activate)|"
    r"has\s+(?:died|grown\s+stronger|evolved|leveled\s+up|levelled\s+up)|"
    r"was\s+a\s+success|"
    r"tier\s+(?:armour|armor|weapon|equipment|item|beast|gauntlets|set)|"
    r"(?:Emperor|Demon|King|God\s*Slayer|Demi-?god|Legendary|Mythic|Intermediate|Basic|Advanced)\s+(?:tier|rank|grade|class|level)|"
    r"blood\s+bank|soul\s+weapon|beast\s+weapon|"
    r"(?:stat|skill|ability|celestial|blood|evolution|system|quest|mana)\s+points?|"
    r"level\s+\d+|exp\s+has\s+been|exp\s+will\s+be|"
    r"skill\s+that\s+can\s+be\s+used)"
    r"|\b\d+\s*/\s*\d+\s*(?:HP|MP|MC|SP|EXP|Exp|Slots?|Pieces?)\b"
    r"|^[+\-]\s*\d+\s*(?:HP|MP|MC|SP|EXP|Exp|Agility|Strength|Stamina|Charm|Defence|Defense)\b"
    r"|^[A-Za-z0-9\s'-]{2,40}\s+-\s+(?:A|An|The|Emperor|Demon|King|God|Basic|Intermediate|Advanced|Legendary)\b"
    r")",
    re.IGNORECASE,
)

LITRPG_DESCRIPTION_HEADER_RE = re.compile(
    r"^(?:\[[^\]\n]+\]\s*)?(?:Attribute|Memory|Aspect|Flaw|Enchantment|Skill|Item)\s+Description\s*[:：]",
    re.IGNORECASE,
)

TRANSLATOR_NOTE_RE = re.compile(
    r"^(?:\[|【|\{)\s*(?:TN|TL|PR|ED|Note|Author|Translator|Editor)\b",
    re.IGNORECASE,
)

FOOTNOTE_MARKER_RE = re.compile(
    r"^(?:\[|【)\s*(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten)\s*(?:\]|】)$",
    re.IGNORECASE,
)

INLINE_QUOTE_RE = re.compile(
    r'(?<!\w)([‘\'\u2018"“])([^"”\'’\u2018\u2019\n\r]+?)([’\'\u2019"”])(?!\w)'
)
INLINE_SINGLE_QUOTE_RE = INLINE_QUOTE_RE  # Backward compatibility
INLINE_BRACKET_RE = re.compile(r"(\[|【)([^\]【\n\r]+?)(\]|】)")

SPEECH_VERB_PREFIX_RE = re.compile(
    rf"(?:{SPEECH_VERBS})\s*[,:]\s*$",
    re.IGNORECASE,
)

SPEECH_VERB_SUFFIX_RE = re.compile(
    rf"^\s*[,]?\s*(?:(?:(?:he|she|they|i|we|[A-Z][a-zA-Z0-9_\'-]*)\s+)?(?:{SPEECH_VERBS})|(?:{SPEECH_VERBS})\s+(?:he|she|they|i|we|[A-Z][a-zA-Z0-9_\'-]*))\b",
    re.IGNORECASE,
)

INLINE_CONNECTIVE_RE = re.compile(
    r"\b(?:called|named|titled|known as|term|category|trait|word|concept|quote|status|header|spelled|from|became|model(?:ed)? after|fianc[eé]e? of|under the|were|was|such as|is|into)\s*(?:the|a|an)?\s*[:]?\s*$",
    re.IGNORECASE,
)

DANGLING_PREP_RE = re.compile(
    r"\b(?:of|using|with|in|on|at|to|for|by|from|as|into|like|through|after|over|between|out|against|during|without|before|under|around|among|and|or|but|nor|so|yet|that|which|who|whom|whose|where|when|why|how|because|although|since|unless|while|is|was|were|became|called|named|titled|known as|his|her|their|its|my|your|our|the|a|an|this|these|those)\s*$",
    re.IGNORECASE,
)
BRACKET_ONLY_RE = re.compile(r"^(\[|【|「|『)[^\]】」』\n\r]+(\]|】|」|』)$")
TERMINAL_PUNCT_RE = re.compile(r"[.!?…:;\"”'’\]】」』]$")


@dataclass
class ParsedSegment:
    text: str
    is_dialogue: bool
    delivery_type: str = "narration"
    continuation_type: str = "none"
    parent_turn_id: str | None = None
    dialogue_chain_id: str | None = None
    is_internal_thought: bool = False
    speaker: str | None = None
    speaker_gender: str | None = None
    raw_speaker_tag: str | None = None

    def __iter__(self):
        yield self.text
        yield self.is_dialogue

    def __getitem__(self, index: int):
        if index == 0:
            return self.text
        if index == 1:
            return self.is_dialogue
        raise IndexError("ParsedSegment index out of range")


class ManuscriptParserService:
    @staticmethod
    def is_invalid_character_name(name: str | None) -> bool:
        """Expose linguistic validator on parser service."""
        return is_invalid_character_name(name)

    @classmethod
    def has_speech_tag(cls, text: str) -> bool:
        """Check if text contains an explicit speech verb pattern (e.g. 'said Holmes', 'he whispered')."""
        if not text:
            return False
        unquoted = QUOTE_SPAN_RE.sub(" ", text).strip()
        if not unquoted:
            return False
        return bool(re.search(rf"\b(?:{SPEECH_VERBS})\b", unquoted, re.IGNORECASE))

    @classmethod
    def speak_unambiguous_numbers(cls, text: str) -> str:
        """Convert plain numbers to spoken words using inflect while preserving dates, currencies, years, and measurements."""
        if not text:
            return ""

        protected_spans = [(m.start(), m.end()) for m in PROTECTED_NUMBER_RE.finditer(text)] + [
            (m.start(), m.end()) for m in re.finditer(r"\b\d+-[A-Z]{2,}[A-Z0-9]*\b", text)
        ]

        def _number_token_to_words(token: str) -> str:
            numeric_token = token.replace(",", "")
            if "." in numeric_token:
                parts = numeric_token.split(".", 1)
                whole = _inflect_engine.number_to_words(int(parts[0]))
                fraction = " ".join(_inflect_engine.number_to_words(int(d)) for d in parts[1])
                return f"{whole} point {fraction}"
            val = int(numeric_token)
            if abs(val) > 999_999_999:
                return token
            return _inflect_engine.number_to_words(val)

        def replace_match(match: re.Match[str]) -> str:
            start = match.start()
            if any(p_start <= start < p_end for p_start, p_end in protected_spans):
                return match.group(0)

            token = match.group(1)
            try:
                return _number_token_to_words(token)
            except Exception:
                return match.group(0)

        def _recompute_protected_spans(src: str) -> list[tuple[int, int]]:
            return [(m.start(), m.end()) for m in PROTECTED_NUMBER_RE.finditer(src)] + [
                (m.start(), m.end()) for m in re.finditer(r"\b\d+-[A-Z]{2,}[A-Z0-9]*\b", src)
            ]

        # Normalize `Lv. 0` / `Lv.10` -> `Level 0` / `Level 10` (strictly when followed by digits)
        text = re.sub(r"\bLv\.?\s*(\d{1,6})\b", r"Level \1", text)

        # Normalize compact LitRPG stat abbreviations ONLY on `Attributes:` lines (never in normal prose)
        _STAT_ABBREV_MAP = {
            "STR": "Strength",
            "DEX": "Dexterity",
            "END": "Endurance",
            "INT": "Intelligence",
            "MYS": "Mystery",
            "CHA": "Charm",
            "LUK": "Luck",
        }

        def _expand_attributes_line(match: re.Match[str]) -> str:
            line = match.group(0)
            for abbr, full in _STAT_ABBREV_MAP.items():
                line = re.sub(rf"(?<=\d\s)\b{abbr}\b", full, line)
            return line

        text = re.sub(r"(?m)^Attributes\s*[:：][^\n]+$", _expand_attributes_line, text)
        text = re.sub(r"(?m)^((?:Main|Sub)\s+Class\s*[:：]\s*)N\.A\.(?!\w)", r"\1None", text)
        protected_spans = _recompute_protected_spans(text)

        # Convert numeric tilde ranges (e.g. `1~2`, `3~4`) -> `one to two`, `three to four`
        def replace_tilde_range(match: re.Match[str]) -> str:
            start = match.start()
            if any(p_start <= start < p_end for p_start, p_end in protected_spans):
                return match.group(0)
            try:
                return f"{_number_token_to_words(match.group(1))} to {_number_token_to_words(match.group(2))}"
            except Exception:
                return match.group(0)

        text = re.sub(
            r"(?<![\w])(\d{1,9}(?:\.\d+)?)\s*~\s*(\d{1,9}(?:\.\d+)?)(?![\w])",
            replace_tilde_range,
            text,
        )
        protected_spans = _recompute_protected_spans(text)

        # Convert per-second rates (e.g. `1.1/s`, `20/s`) -> `one point one per second`
        def replace_per_second(match: re.Match[str]) -> str:
            start = match.start()
            if any(p_start <= start < p_end for p_start, p_end in protected_spans):
                return match.group(0)
            try:
                return f"{_number_token_to_words(match.group(1))} per second"
            except Exception:
                return match.group(0)

        text = re.sub(r"(?<![\w/])(\d{1,9}(?:\.\d+)?)\s*/s\b", replace_per_second, text)
        protected_spans = _recompute_protected_spans(text)

        # Convert digit percentages (e.g. `10%`, `2.0%`) -> `ten percent`, `two point zero percent`
        def replace_percent(match: re.Match[str]) -> str:
            start = match.start()
            if any(p_start <= start < p_end for p_start, p_end in protected_spans):
                return match.group(0)
            try:
                prefix = "plus " if match.group(1) == "+" else ""
                return f"{prefix}{_number_token_to_words(match.group(2))} percent"
            except Exception:
                return match.group(0)

        text = re.sub(
            r"(?<![\w\]])(\+?)(\d{1,3}(?:,\d{3})+|\d{1,9})(?:\.(\d+))?%",
            lambda m: (
                replace_percent(m)
                if not m.group(3)
                else (
                    f"{'plus ' if m.group(1) == '+' else ''}{_number_token_to_words(f'{m.group(2)}.{m.group(3)}')} percent"
                )
            ),
            text,
        )
        protected_spans = _recompute_protected_spans(text)

        # Convert LitRPG stat fractions (e.g. 10/10, 0/100, 14/ 30) to spoken "X out of Y"
        # while respecting protected spans (such as 3-part dates like 12/04/2024).
        def replace_fraction(match: re.Match[str]) -> str:
            start = match.start()
            if any(p_start <= start < p_end for p_start, p_end in protected_spans):
                return match.group(0)
            try:
                num = int(match.group(1))
                den = int(match.group(2))
                if (num == 24 and den == 7) or abs(num) > 999_999_999 or abs(den) > 999_999_999:
                    return match.group(0)
                return f"{_inflect_engine.number_to_words(num)} out of {_inflect_engine.number_to_words(den)}"
            except Exception:
                return match.group(0)

        text = re.sub(r"(?<![\w/])(\d{1,9})\s*/\s*(\d{1,9})(?![\w/])", replace_fraction, text)
        # Recompute protected spans after fraction expansion
        protected_spans = _recompute_protected_spans(text)

        # Convert explicit stat bonus modifiers (e.g. "+3", "+50") to "plus three", "plus fifty"
        def replace_plus(match: re.Match[str]) -> str:
            start = match.start()
            if any(p_start <= start < p_end for p_start, p_end in protected_spans):
                return match.group(0)
            try:
                val = int(match.group(1))
                if abs(val) > 999_999_999:
                    return match.group(0)
                return f"plus {_inflect_engine.number_to_words(val)}"
            except Exception:
                return match.group(0)

        text = re.sub(r"(?<![\w\]])\+(\d{1,9})(?![\w\[])", replace_plus, text)
        protected_spans = _recompute_protected_spans(text)

        return UNAMBIGUOUS_NUMBER_RE.sub(replace_match, text)

    @staticmethod
    def normalize_dialogue_quotes(text: str) -> str:
        """
        Normalize pseudo-double quotes and malformed web-novel quotation marks:
        - Consecutive single quotes ('' or ‘' or '’ or ‘’) simulating double quotes -> "
        - Asymmetric curly/straight quote combinations
        """
        if not text:
            return ""
        res = re.sub(r"''", '"', text)
        res = re.sub(r"[‘\u2018]'", '"', res)
        res = re.sub(r"'[’\u2019]", '"', res)
        res = re.sub(r"[‘\u2018][’\u2019]", '"', res)
        res = re.sub(r"[’\u2019]'", '"', res)
        return res

    @classmethod
    def collapse_bracket_newlines(cls, text: str, max_len: int = 3000) -> str:
        """
        Collapse internal double newlines (`\\n\\s*\\n`) inside bracketed status windows / skill cards.
        Uses bracket-depth tracking for explicit system headers (e.g. `[System: ...]`) so inner
        `[Skill]` / `[Reward]` tags do not prematurely close the outer wrapper.
        """
        if not text or "[" not in text:
            return text

        out: list[str] = []
        i = 0
        n = len(text)
        _header_re = re.compile(
            r"^\[\s*(?:System|Status|Notice|Alert|Quest|Notification)\s*[:：]",
            re.IGNORECASE,
        )

        while i < n:
            ch = text[i]
            if ch == "[" and _header_re.match(text[i : i + 64]):
                depth = 0
                j = i
                limit = min(n, i + max_len)
                matched_end = -1
                while j < limit:
                    c = text[j]
                    if c == "[":
                        depth += 1
                    elif c == "]":
                        depth -= 1
                        if depth == 0:
                            matched_end = j
                            break
                    elif c == "\n" and text[j + 1 : j + 16].lstrip().lower().startswith("chapter "):
                        break
                    j += 1

                if matched_end != -1:
                    inner = text[i + 1 : matched_end]
                    if not any(k in inner[:60].lower() for k in ("to my father", "to my mother")):
                        collapsed = re.sub(r"\n\s*\n", "\n", inner)
                        out.append(f"[{collapsed}]")
                        i = matched_end + 1
                        continue

            out.append(ch)
            i += 1

        joined = "".join(out)

        def _collapse_simple_bracket(m: re.Match[str]) -> str:
            inner = m.group(1)
            if len(inner) <= 2500 and not any(
                k in inner[:60].lower() for k in ("to my father", "to my mother")
            ):
                collapsed = re.sub(r"\n\s*\n", "\n", inner)
                return f"[{collapsed}]"
            return m.group(0)

        return re.sub(r"\[([^\[\]]+)\]", _collapse_simple_bracket, joined)

    @staticmethod
    def is_balanced_system_bracket_block(text: str) -> bool:
        """Return True if `text` starts with a `SYSTEM_PROMPT_RE` `[Header:` and closes cleanly at the end."""
        t = (text or "").strip()
        if not t.startswith("[") or not t.endswith("]"):
            return False
        if not SYSTEM_PROMPT_RE.match(t):
            return False
        depth = 0
        for idx, ch in enumerate(t):
            if ch == "[":
                depth += 1
            elif ch == "]":
                depth -= 1
                if depth == 0:
                    return idx == len(t) - 1
                if depth < 0:
                    return False
        return False

    @classmethod
    def strip_system_figurehead(cls, text: str) -> str:
        """
        If `text` is wrapped in a figurehead `[System: ...]` envelope (with balanced brackets),
        strip ONLY the outer `[System:` prefix and its matching final `]`, preserving inner `[...]` tags.
        """
        t = (text or "").strip()
        m = re.match(r"^\[\s*System\s*[:：][ \t]*\n?", t, re.IGNORECASE)
        if m and cls.is_balanced_system_bracket_block(t):
            inner = t[m.end() : -1].strip()
            return inner or t
        return t

    @classmethod
    def split_system_prompt_chunks(cls, text: str, max_chars: int = 200) -> list[str]:
        """
        Split an already-identified `system_prompt` block into TTS-safe chunks (<= `max_chars`),
        preserving line breaks first and breaking oversized single lines on sentences / clauses / spaces.
        """
        cleaned = re.sub(r"\r\n|\r", "\n", (text or "").strip())
        if not cleaned:
            return []
        if len(cleaned) <= max_chars:
            return [cleaned]

        def _split_long_line(line: str) -> list[str]:
            if len(line) <= max_chars:
                return [line]
            parts: list[str] = []
            # Split first by sentence boundaries, then clauses, then words
            sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", line) if s.strip()]
            for sent in sentences:
                if len(sent) <= max_chars:
                    parts.append(sent)
                    continue
                clauses = [c.strip() for c in re.split(r"(?<=[,;:])\s+", sent) if c.strip()]
                curr = ""
                for cl in clauses:
                    if curr and len(curr) + 1 + len(cl) <= max_chars:
                        curr = f"{curr} {cl}"
                    elif len(cl) <= max_chars:
                        if curr:
                            parts.append(curr)
                        curr = cl
                    else:
                        if curr:
                            parts.append(curr)
                            curr = ""
                        words = cl.split()
                        w_curr = ""
                        for w in words:
                            if w_curr and len(w_curr) + 1 + len(w) <= max_chars:
                                w_curr = f"{w_curr} {w}"
                            elif w_curr:
                                parts.append(w_curr)
                                w_curr = w
                            else:
                                w_curr = w
                        if w_curr:
                            parts.append(w_curr)
                if curr:
                    parts.append(curr)
            return parts

        raw_lines = [ln.strip() for ln in cleaned.splitlines() if ln.strip()]
        atomic_lines: list[str] = []
        for rl in raw_lines:
            atomic_lines.extend(_split_long_line(rl))

        chunks: list[str] = []
        curr = ""
        for al in atomic_lines:
            if curr and len(curr) + 1 + len(al) <= max_chars:
                curr = f"{curr}\n{al}"
            else:
                if curr:
                    chunks.append(curr)
                curr = al
        if curr:
            chunks.append(curr)
        return chunks

    @classmethod
    def clean_text(cls, text: str, options: ParseOptionsSchema) -> str:
        """Apply configurable cleaning options to the raw text."""
        result = text

        # -1. Normalize manuscript ligatures (e.g. ﬀ -> ff, ﬃ -> ffi)
        result = result.translate(LIGATURE_TRANS)

        # -0.5. Strip inline HTML footnote tags (e.g. <sup>1</sup>) and normalize <<Book Title>> angle quotes
        result = re.sub(r"</?sup\b[^>]*>(?:\s*\d+\s*</sup>)?", "", result, flags=re.IGNORECASE)
        result = re.sub(r"<sup>\s*[^<\n]{1,20}\s*</sup>", "", result, flags=re.IGNORECASE)
        result = re.sub(r"<<([^>\n]{2,120})>{1,2}", r"\1", result)

        # 0. Always normalize malformed quote patterns
        result = cls.normalize_dialogue_quotes(result)

        # 0b. Normalize inline scene breaks (* * *, ***, etc.) that are glued inside text/dialogue lines
        result = re.sub(
            r"(?<=\S)[ \t]*(\*(?:[ \t]*\*){2,9})[ \t]*(?=\S)",
            r"\n\n\1\n\n",
            result,
        )

        # 0c. Collapse internal double newlines inside bracketed status windows / skill cards
        # using depth-aware matching for `[System: ...]` so nested `[Skill]` tags stay inside.
        result = cls.collapse_bracket_newlines(result)

        # 1. Remove extra whitespace
        if options.remove_whitespace:
            result = result.replace("\u00a0", " ").replace("\u200b", "")
            result = re.sub(r"[ \t]+", " ", result)
            result = "\n".join(line.strip() for line in result.splitlines())

        # 2. Normalize paragraph breaks
        if options.normalize_paragraphs:
            result = re.sub(r"\r\n|\r", "\n", result)
            result = re.sub(r"\n{3,}", "\n\n", result)

        # 3. Fix common punctuation spacing (horizontal spaces only so paragraphs are preserved)
        if options.fix_punctuation_spacing:
            result = re.sub(r"[ \t]+([,.:;?!])", r"\1", result)
            result = re.sub(r"([.?!])[ \t]{2,}", r"\1 ", result)
            result = re.sub(r"--+", "—", result)

        # 4. Spoken number conversion via inflect
        if options.speak_unambiguous_numbers:
            result = cls.speak_unambiguous_numbers(result)

        return result

    @staticmethod
    def extract_from_docx_bytes(data: bytes) -> str:
        """Extract text from DOCX bytes using standard library zipfile and XML parsing."""
        try:
            with zipfile.ZipFile(io.BytesIO(data), "r") as docx_zip:
                xml_content = docx_zip.read("word/document.xml")
                root = ET.fromstring(xml_content)
                namespaces = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
                paragraphs = []
                for p in root.iterfind(".//w:p", namespaces):
                    texts = [t.text for t in p.iterfind(".//w:t", namespaces) if t.text]
                    if texts:
                        paragraphs.append("".join(texts))
                return "\n\n".join(paragraphs)
        except Exception as exc:
            logger.error("Failed to extract text from DOCX bytes: %s", exc)
            return ""

    @staticmethod
    def extract_from_epub_bytes(data: bytes) -> str:
        """Extract structured text from EPUB bytes using standard library zipfile with HTML block preservation and spine ordering."""
        try:
            with zipfile.ZipFile(io.BytesIO(data), "r") as epub_zip:
                # 1. Attempt to resolve reading order via EPUB spine (content.opf)
                ordered_files: list[str] = []
                try:
                    opf_files = [f for f in epub_zip.namelist() if f.endswith(".opf")]
                    if opf_files:
                        opf_path = opf_files[0]
                        opf_dir = str(Path(opf_path).parent)
                        if opf_dir == ".":
                            opf_dir = ""
                        opf_data = epub_zip.read(opf_path)
                        root = ET.fromstring(opf_data)
                        manifest: dict[str, str] = {}
                        for item in root.iter():
                            if (
                                item.tag.endswith("item")
                                and "id" in item.attrib
                                and "href" in item.attrib
                            ):
                                href = item.attrib["href"]
                                full_href = f"{opf_dir}/{href}".lstrip("/") if opf_dir else href
                                manifest[item.attrib["id"]] = full_href
                        for itemref in root.iter():
                            if itemref.tag.endswith("itemref") and "idref" in itemref.attrib:
                                idref = itemref.attrib["idref"]
                                if idref in manifest and manifest[idref] in epub_zip.namelist():
                                    ordered_files.append(manifest[idref])
                except Exception as opf_err:
                    logger.debug(
                        "Could not parse EPUB spine, falling back to sorted files: %s", opf_err
                    )

                if not ordered_files:
                    ordered_files = sorted(
                        [f for f in epub_zip.namelist() if f.endswith((".xhtml", ".html", ".htm"))]
                    )

                # Build optional TOC title map from .ncx so chapters missing in-body headings
                # (common in web-novel EPUBs) still receive their real chapter heading.
                toc_titles: dict[str, str] = {}
                try:
                    ncx_files = [f for f in epub_zip.namelist() if f.endswith(".ncx")]
                    if ncx_files:
                        ncx_path = ncx_files[0]
                        ncx_dir = str(Path(ncx_path).parent)
                        if ncx_dir == ".":
                            ncx_dir = ""
                        ncx_root = ET.fromstring(epub_zip.read(ncx_path))
                        for nav_point in ncx_root.iter():
                            if not nav_point.tag.endswith("navPoint"):
                                continue
                            lbl = None
                            src = None
                            for el in nav_point.iter():
                                if el.tag.endswith("text") and el.text and lbl is None:
                                    lbl = el.text.strip()
                                elif el.tag.endswith("content") and el.attrib.get("src") and src is None:
                                    src = el.attrib["src"].split("#", 1)[0].strip()
                            if lbl and src:
                                full_src = f"{ncx_dir}/{src}".lstrip("/") if ncx_dir else src
                                toc_titles[full_src] = lbl
                except Exception as ncx_err:
                    logger.debug("Could not parse EPUB NCX TOC titles: %s", ncx_err)

                extracted_parts: list[str] = []
                for html_file in ordered_files:
                    raw_html = epub_zip.read(html_file).decode("utf-8", errors="ignore")
                    # 1. Strip non-content tags and their contents (head, style, script, svg, noscript)
                    cleaned = re.sub(
                        r"<(head|style|script|svg|noscript)[^>]*>.*?</\1>",
                        "",
                        raw_html,
                        flags=re.DOTALL | re.IGNORECASE,
                    )
                    # 2. Convert breaks and block tags to explicit newlines
                    cleaned = re.sub(r"<br\s*/?>", "\n", cleaned, flags=re.IGNORECASE)
                    cleaned = re.sub(
                        r"</?(?:p|div|h[1-6]|li|blockquote|section|article|header|footer|aside|tr|hr)[^>]*>",
                        "\n\n",
                        cleaned,
                        flags=re.IGNORECASE,
                    )
                    # 3. Strip all remaining inline HTML tags
                    cleaned = re.sub(r"<[^>]+>", "", cleaned)
                    # 4. Unescape HTML entities (&amp;, &quot;, &#39;, &lt;, &gt;, etc.)
                    cleaned = html.unescape(cleaned)
                    # 5. Clean whitespace on each line while preserving paragraph breaks
                    lines = [
                        re.sub(r"[ \t\u00a0]+", " ", line).strip() for line in cleaned.splitlines()
                    ]
                    text = "\n".join(lines)
                    text = re.sub(r"\n{3,}", "\n\n", text).strip()
                    if text:
                        toc_title = toc_titles.get(html_file)
                        if toc_title:
                            first_line = text.splitlines()[0].strip()
                            has_heading = bool(
                                re.match(
                                    r"^(?:Chapter|Ch\.?|Episode|Ep\.?|Prologue|Epilogue|Side\s+Story)\b",
                                    first_line,
                                    re.IGNORECASE,
                                )
                            )
                            if not has_heading:
                                # Normalize 'Chapter 2988 Long Live the King' -> 'Chapter 2988: Long Live the King'
                                norm_toc = re.sub(
                                    r"^(Chapter\s+\d+)\s+(?![:\-–—\.])(.+)$",
                                    r"\1: \2",
                                    toc_title.strip(),
                                    flags=re.IGNORECASE,
                                )
                                text = f"{norm_toc}\n\n{text}"
                        extracted_parts.append(text)
                return "\n\n\n".join(extracted_parts)
        except Exception as exc:
            logger.error("Failed to extract text from EPUB bytes: %s", exc)
            return ""

    @staticmethod
    def extract_from_pdf_bytes(
        data: bytes,
        *,
        max_pages: int = 2000,
        max_chars: int = 5_000_000,
    ) -> str:
        """Extract plain text from a text-based PDF manuscript with strict page and character bounds."""
        if not data:
            return ""
        try:
            from pypdf import PdfReader

            reader = PdfReader(io.BytesIO(data), strict=False)
            pages = reader.pages[:max_pages]
            extracted: list[str] = []
            total_chars = 0
            for page in pages:
                page_text = (page.extract_text() or "").strip()
                if not page_text:
                    continue
                if total_chars + len(page_text) > max_chars:
                    remaining = max(0, max_chars - total_chars)
                    if remaining > 0:
                        extracted.append(page_text[:remaining])
                    logger.warning(
                        "PDF extraction reached max_chars limit (%d); truncating remaining pages.",
                        max_chars,
                    )
                    break
                extracted.append(page_text)
                total_chars += len(page_text)
            return "\n\n".join(extracted)
        except Exception as exc:
            logger.error("Failed to extract text from PDF bytes: %s", exc)
            return ""

    @staticmethod
    def extract_from_text_bytes(data: bytes) -> str:
        """Decode plain text bytes with multi-encoding fallbacks."""
        for enc in ("utf-8", "utf-8-sig", "latin-1", "cp1252"):
            try:
                return data.decode(encoding=enc)
            except Exception:
                continue
        return data.decode("utf-8", errors="ignore")

    @classmethod
    def read_manuscript_bytes(cls, data: bytes, filename: str) -> str:
        """Route manuscript bytes to the proper extractor based on filename extension."""
        suffix = filename.lower().split(".")[-1] if "." in filename else "txt"
        if suffix == "docx":
            return cls.extract_from_docx_bytes(data)
        if suffix == "epub":
            return cls.extract_from_epub_bytes(data)
        if suffix == "pdf":
            return cls.extract_from_pdf_bytes(data)
        return cls.extract_from_text_bytes(data)

    @classmethod
    def split_sentence_fragments(cls, text: str) -> list[str]:
        """Split text into sentence units respecting closing quotes and ignoring common non-terminal abbreviations."""
        if not text:
            return []
        fragments: list[str] = []
        start = 0
        for match in SENTENCE_BOUNDARY.finditer(text):
            prefix = text[: match.start()].rstrip().lower()
            previous = prefix.rsplit(maxsplit=1)[-1].lstrip("\"'“‘([") if prefix else ""
            if previous in NON_TERMINAL_ABBREVIATIONS:
                continue
            boundary = match.start() + len(match.group("closing"))
            fragment = text[start:boundary].strip()
            if fragment:
                fragments.append(fragment)
            start = match.end()
        tail = text[start:].strip()
        if tail:
            fragments.append(tail)
        return fragments

    @classmethod
    def is_dash_dialogue(cls, text: str) -> bool:
        """
        Check if a line starting with an em-dash, box bar, or hyphen (—, ─, –, -)
        is a quotation dash introducing spoken character dialogue.
        """
        t = text.strip()
        if not t or not DASH_DIALOGUE_PREFIX_RE.match(t):
            return False
        if NARRATIVE_TRANSITION_PREFIX_RE.match(t) and not t.endswith(("?", "!")):
            return False
        if SCENE_BREAK_RE.match(t):
            return False
        inner = re.sub(r"^[─—–\-]\s*", "", t).strip()
        if not inner or not re.search(r"\w", inner):
            return False
        # ASCII hyphen bullet list items without terminal punctuation (e.g. "- Magic resonance", "- Fast casting")
        if t.startswith("-") and not t.endswith((".", "!", "?", '"', "”", "’", "'")):
            return False
        return True

    @classmethod
    def is_angle_bracket_system_prompt(cls, text: str) -> bool:
        """
        Check if a standalone segment enclosed in angle brackets <...> (e.g. '<User: Quinn Talen>',
        '<HP 10/10>', '<Daily Quest: Drink two litres of water>', '<Optional Quest has been granted>.')
        is a LitRPG system notification or status line.
        Ignores inline pronunciation annotations (<word|CMU>) and stray '>' typos inside dialogue.
        """
        t = text.strip()
        if not t or not t.startswith("<"):
            return False
        # Ignore <word|CMU_PHONEMES> pronunciation markup
        if "|" in t:
            return False
        # Standalone <...> with optional trailing period
        if re.fullmatch(r"<[^<>\n]+>\.?", t):
            inner = t[1:].rstrip(".").rstrip(">").strip()
            return bool(inner and re.search(r"[A-Za-z0-9]", inner))
        # Malformed unclosed stat line (e.g. "< Strength + 3")
        if re.fullmatch(r"<\s*[A-Za-z][A-Za-z\s]{1,25}\s*[+\-:=]\s*\d+\s*", t):
            return True
        return False

    @classmethod
    def is_short_bracket_system_prompt(cls, text: str) -> bool:
        """
        Check if a bracketed segment [...] or 【...】 is a LitRPG system notification
        or stat label (e.g. [System: ...], [Status: ...], [Condition: Scared], [Strength +5])
        rather than character dialogue, spellcasting, or telepathy.
        Asian quotes 「...」 and 『...』 are speech quotation marks in web novels, never system prompts.
        """
        t = text.strip()
        # Asian quotation marks 「...」 and 『...』 are speech quotation marks in web novels, never system prompts
        if (t.startswith("「") and t.endswith("」")) or (t.startswith("『") and t.endswith("』")):
            return False

        is_enclosed = (t.startswith("[") and t.endswith("]")) or (
            t.startswith("【") and t.endswith("】")
        )
        if not is_enclosed:
            return False

        if TRANSLATOR_NOTE_RE.search(t) or FOOTNOTE_MARKER_RE.match(t):
            return False

        # Explicit LitRPG system notification keywords (System:, Status:, Notice:, Quest:, Skill:, Item:, etc.)
        if SYSTEM_PROMPT_RE.search(t):
            return True

        inner = t[1:-1].strip()

        # Item / Memory card description pattern: e.g. [Silver Bell: a small memento...] or [Where is my eye?] Enchantment
        if re.search(
            r"^(?:[A-Za-z0-9\s'-]+:\s*(?:a|an|the|this|crafted|forged|once|borne|helps)\b)",
            inner,
            re.IGNORECASE,
        ):
            return True

        # Explicit LitRPG system notification sentences/stat lines (even if they contain "you" or end with "."),
        # but never hijack first-person telepathy/divine speech ("I", "me", "my", "we", "us", "our").
        has_first_person = bool(re.search(r"\b(?:I|I['’](?:m|ll|ve|d)|my|me|we|us|our)\b", inner))
        if not has_first_person and LITRPG_NOTIFICATION_RE.search(inner):
            return True
        # Game/LitRPG appraisal or NPC combat-strength commentary inside standalone [...]
        if not has_first_person and re.search(
            r"\b(?:combat\s+strength|NPC|EXP|experience\s+points|power\s+level|energy\s+rank)\b",
            inner,
            re.IGNORECASE,
        ):
            return True
        # Telepathic or conversational dialogue contains conversational clauses, questions, exclamations, or terminal periods
        if (
            inner.endswith(("?", "!", ".", "~", "…"))
            or "..." in inner
            or "…" in inner
            or "~" in inner
            or re.search(r"[.!?]\s+[A-Z]", inner)
        ):
            return False
        # If it contains conversational pronouns or contractions (e.g. [Wait, I'm here], [Help me], [Are you ready]), it's speech
        if re.search(
            r"\b(?:I|you|he|she|we|they|me|my|your|us|them|can't|don't|won't|let's|please)\b",
            inner,
            re.IGNORECASE,
        ):
            return False

        # Conversational / vocal interjections or movement commands directed at characters
        first_word = re.sub(r"[^\w]", "", inner.split()[0]).lower() if inner.split() else ""
        if first_word in {
            "oh",
            "ohh",
            "ohhh",
            "ah",
            "ahh",
            "ahhh",
            "eh",
            "ehh",
            "ehhh",
            "uh",
            "uhm",
            "um",
            "umm",
            "hmm",
            "hm",
            "geez",
            "huh",
            "yeah",
            "kyaa",
            "kyaaa",
            "kyaaaa",
            "heuk",
            "keuk",
            "whoa",
            "wow",
        }:
            return False
        if inner.lower() in {"run away", "stop", "wait", "look out", "come here"}:
            return False

        # Numerical stat adjustments (e.g. [Store Currency + five], [Level: 3], [HP: 100/100])
        if re.search(
            r"\b(?:Level|Rank|Tier|HP|MP|EXP|Cost|Damage|Bonus|Currency)\s*[:=+\-]\s*\d+",
            inner,
            re.IGNORECASE,
        ):
            return True
        if re.search(
            r"^[A-Za-z0-9\s]+(?:\s*[+\-]\s*(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten))\s*$",
            inner,
            re.IGNORECASE,
        ):
            return True

        # Explicit stat tags or condition badges (e.g. [Condition: Poisoned], [Status: Normal], [Title: Wolf Slayer])
        if re.search(
            r"\b(?:Status|Condition|Buff|Debuff|Title|Trait|Effect|Resistance|Affinity)\s*:",
            inner,
            re.IGNORECASE,
        ):
            return True

        # Standalone skill names or game tags of up to 4 words without sentence punctuation (e.g. [Flash], [Heavy Strike], [Inspect])
        words = inner.split()
        return len(words) <= 4 and not inner.endswith(".")

    @classmethod
    def is_inline_quote(cls, text: str, start: int, end: int, inner: str) -> bool:
        """
        Determine whether a single- or double-quoted span is an inline proper noun, title, or concept
        (e.g., 'Familiar Contract Ceremony', 'Arcanum', 'Tumultus', 'protagonist', "Noble Etiquette", "Imperial University")
        embedded within a narration clause, rather than standalone dialogue.
        """
        inner_stripped = inner.strip()
        if not inner_stripped:
            return False
        # Multiple sentences inside quotes is not an inline term
        if re.search(r"[.!?]\s+", inner_stripped):
            return False

        prefix = text[:start].rstrip()
        suffix = text[end:].lstrip()

        is_mid_sentence_prefix = bool(prefix) and prefix[-1] not in '.!?\n\r"“'
        prefix_ends_dialogue_intro = bool(prefix) and prefix[-1] in ",:"
        words = inner_stripped.split()

        # 0. Reverential / deity pronouns in quotes (e.g. “His” limpid eyes..., As soon as “He” said that...)
        # Unless punctuated as a standalone exclamation/question ("Him?", "He!"), these are inline pronouns, never dialogue.
        if (
            len(words) == 1
            and inner_stripped[-1] not in "!?"
            and inner_stripped.rstrip(".,;:").lower() in DEITY_PRONOUNS
        ):
            if (is_mid_sentence_prefix and not prefix_ends_dialogue_intro) or (
                bool(suffix) and (suffix[0].islower() or suffix[0] in ",.;:’'")
            ):
                return True

        # If suffix or prefix is an overt speech attribution tag, treat as dialogue
        if SPEECH_VERB_SUFFIX_RE.search(suffix) or SPEECH_VERB_PREFIX_RE.search(prefix):
            return False

        # If inner text ends with terminal sentence punctuation, it is normally a spoken utterance
        # or thought — EXCEPT short 1–4 word scare/emphasis quotes embedded directly inside a clause
        # without a dialogue-introducing comma/colon (e.g. 'the “acting method!”', 'other “materials.”',
        # 'doing a “divination.”', 'crimson ‘veil.’'). Because the terminal punctuation sits inside
        # the quote, the next sentence naturally begins with an uppercase letter, so return True directly.
        if inner_stripped[-1] in ".!?":
            if is_mid_sentence_prefix and not prefix_ends_dialogue_intro and len(words) <= 4:
                return True
            return False

        is_mid_sentence_suffix = bool(suffix) and (
            suffix[0].islower()
            or suffix.startswith((",", ";", ":", "—", "–", "...", "-"))
            or (suffix[0] in ".!?" and is_mid_sentence_prefix)
            or (inner_stripped.endswith(",") and suffix.startswith(("“", '"', "‘", "'")))
        )

        has_connective = bool(INLINE_CONNECTIVE_RE.search(prefix))

        if len(words) > 20:
            return False

        if has_connective:
            return True

        return (is_mid_sentence_prefix and is_mid_sentence_suffix) or (
            is_mid_sentence_prefix and (not suffix or suffix.startswith("."))
        )

    # Retain alias for backward compatibility
    is_inline_single_quote = is_inline_quote

    @classmethod
    def protect_inline_quotes(cls, text: str) -> tuple[str, dict[str, str]]:
        """Temporarily protect inline single- and double-quoted terms from QUOTE_SPAN_RE splitting."""
        mapping: dict[str, str] = {}

        def repl(m: re.Match[str]) -> str:
            if cls.is_inline_quote(text, m.start(), m.end(), m.group(2)):
                key = f"\ue002{len(mapping)}\ue003"
                mapping[key] = m.group(0)
                return key
            return m.group(0)

        subbed = INLINE_QUOTE_RE.sub(repl, text)
        return subbed, mapping

    # Retain alias for backward compatibility
    protect_inline_single_quotes = protect_inline_quotes

    @classmethod
    def restore_inline_quotes(cls, text: str, mapping: dict[str, str]) -> str:
        """Restore protected inline quoted terms to their original text."""
        res = text
        for k, v in mapping.items():
            res = res.replace(k, v)
        return res

    # Retain alias for backward compatibility
    restore_inline_single_quotes = restore_inline_quotes

    @classmethod
    def is_inline_bracket(cls, text: str, start: int, end: int, inner: str) -> bool:
        """
        Check if a bracketed term [Skill], 【Skill】 is an inline syntactic constituent
        (e.g. 'using [Vision]', 'of [Psychokinesis] was slow', 'his [Characteristic]')
        rather than a standalone system card, notification banner, or dialogue quote.
        """
        inner_stripped = inner.strip()
        if not inner_stripped:
            return False

        # If it explicitly matches system prompt header syntax with a colon or multi-word header (System:, Notice:, Quest:), do not treat as inline
        if re.search(
            r"^(?:System|Notice|Alert|Quest|Warning|Notification|Status|Mission)\s*[:：]",
            inner_stripped,
            re.IGNORECASE,
        ):
            return False

        # If it matches translator notes, do not treat as inline bracket
        if TRANSLATOR_NOTE_RE.search(f"[{inner_stripped}]"):
            return False

        # Numeric footnote markers like [1], [2] attached to a sentence stay inline in narration
        if re.fullmatch(r"\d+", inner_stripped):
            return bool(text[:start].rstrip())

        # If inner text has multiple sentences or ends in terminal sentence punctuation, it's not an inline term
        if inner_stripped[-1] in ".!?" or re.search(r"[.!?]\s+[A-Z]", inner_stripped):
            return False

        prefix = text[:start].rstrip()
        suffix = text[end:].lstrip()

        words = inner_stripped.split()
        if len(words) > 10:
            return False

        is_mid_sentence_prefix = bool(prefix) and prefix[-1] not in '.!?\n\r"“'
        is_mid_sentence_suffix = bool(suffix) and (
            suffix[0].islower()
            or suffix.startswith((",", ";", ":", "—", "–", "...", "-"))
            or suffix.startswith(("’s", "'s", "’", "'"))
            or (suffix[0] in ".!?" and is_mid_sentence_prefix)
        )

        # Even at the start of a sentence (e.g. "[Basic Assembly] was a core skill."),
        # a short bracketed skill/class/item name followed directly by a lowercase continuation
        # or possessive ('s) is a grammatical subject in narration, not a standalone system card.
        if not prefix or prefix[-1] in ".!?\n\r":
            return (
                len(words) <= 6
                and ":" not in inner_stripped
                and bool(suffix)
                and (suffix[0].islower() or suffix.startswith(("’s", "'s", ",", ";", "—", "–")))
            )

        return (is_mid_sentence_prefix and is_mid_sentence_suffix) or (
            is_mid_sentence_prefix and (not suffix or suffix.startswith("."))
        )

    @classmethod
    def protect_inline_brackets(cls, text: str) -> tuple[str, dict[str, str]]:
        """Temporarily protect inline bracketed skill/item nouns from QUOTE_SPAN_RE splitting."""
        mapping: dict[str, str] = {}

        def repl(m: re.Match[str]) -> str:
            if cls.is_inline_bracket(text, m.start(), m.end(), m.group(2)):
                key = f"\ue004{len(mapping)}\ue005"
                mapping[key] = m.group(0)
                return key
            return m.group(0)

        subbed = INLINE_BRACKET_RE.sub(repl, text)
        return subbed, mapping

    @classmethod
    def restore_inline_brackets(cls, text: str, mapping: dict[str, str]) -> str:
        """Restore protected inline bracketed terms to their original text."""
        res = text
        for k, v in mapping.items():
            res = res.replace(k, v)
        return res

    @classmethod
    def split_unclosed_opening_quote(cls, protected_text: str) -> tuple[str, str] | None:
        """
        Detect an unclosed opening double quote in a paragraph (standard English multi-paragraph
        dialogue convention where continuing speech paragraphs open with “ or " without a closing quote).
        Must be called on text where inline quotes have already been protected.
        Returns (leading_narration, dialogue_tail) or None if no unclosed opening quote exists.
        """
        if not protected_text:
            return None

        # Case 1: Curly opening quote “ without a subsequent closing ”
        curly_idx = protected_text.find("\u201c")
        if curly_idx != -1 and "\u201d" not in protected_text[curly_idx + 1 :]:
            tail = protected_text[curly_idx:].strip()
            if len(tail) > 1 and re.search(r"\w", tail[1:]):
                return protected_text[:curly_idx].strip(), tail

        # Case 2: Unpaired straight double quote " introducing speech (at start or after space/comma/colon/dash)
        if protected_text.count('"') % 2 == 1:
            m = re.search(r'(?:^|(?<=[\s,:—–\-(]))"(?=[^\s"])', protected_text)
            if m:
                q_idx = m.start()
                tail = protected_text[q_idx:].strip()
                if len(tail) > 1 and re.search(r"\w", tail[1:]):
                    return protected_text[:q_idx].strip(), tail

        return None

    @classmethod
    def protect_contractions(cls, text: str) -> tuple[str, dict[str, str]]:
        """Temporarily protect word-internal contractions (e.g. didn't, I'm, it's) from single quote splitting."""
        mapping: dict[str, str] = {}

        def repl(match: re.Match[str]) -> str:
            key = f"\ue000{len(mapping)}\ue001"
            mapping[key] = match.group(0)
            return key

        subbed = re.sub(r"(?<=[a-zA-Z])['\u2019](?=[a-zA-Z])", repl, text)
        return subbed, mapping

    @classmethod
    def restore_contractions(cls, text: str, mapping: dict[str, str]) -> str:
        """Restore protected contractions to their original representation."""
        res = text
        for k, v in mapping.items():
            res = res.replace(k, v)
        return res

    @classmethod
    def stitch_dangling_paragraphs(cls, paragraphs: list[str]) -> list[str]:
        """
        Stitch together paragraphs that were accidentally split mid-sentence by EPUB/HTML block tags
        or scraper formatting (e.g. 'The Memorize of' + '[Psychokinesis]' + 'was unbelievably slow.'
        or 'I saw the condition of Memorize using' + '[Vision]' followed by a status window).
        Preserves complete grammatical units and prevents sentence amputation.
        """
        if not paragraphs:
            return []
        stitched: list[str] = []
        i = 0
        n = len(paragraphs)
        while i < n:
            curr = paragraphs[i].strip()
            if not curr:
                i += 1
                continue

            # Check if curr ends without terminal punctuation
            if not TERMINAL_PUNCT_RE.search(curr):
                # Lookahead 1: curr + bracket term + lowercase continuation
                if i + 1 < n and BRACKET_ONLY_RE.match(paragraphs[i + 1].strip()):
                    next_p = paragraphs[i + 1].strip()
                    if (
                        i + 2 < n
                        and paragraphs[i + 2].strip()
                        and (
                            paragraphs[i + 2].strip()[0].islower()
                            or paragraphs[i + 2].strip().startswith((",", ";", "—", "–"))
                        )
                    ):
                        third_p = paragraphs[i + 2].strip()
                        curr = f"{curr} {next_p} {third_p}"
                        i += 3
                        while i < n and (
                            paragraphs[i].strip()
                            and (
                                paragraphs[i].strip()[0].islower()
                                or paragraphs[i].strip().startswith((",", ";", "—", "–"))
                            )
                        ):
                            curr = f"{curr} {paragraphs[i].strip()}"
                            i += 1
                        stitched.append(curr)
                        continue
                    elif DANGLING_PREP_RE.search(curr):
                        curr = f"{curr} {next_p}."
                        stitched.append(curr)
                        i += 2
                        continue
                # Lookahead 2: curr + lowercase continuation (hard-wrap or broken paragraph)
                elif (
                    i + 1 < n
                    and paragraphs[i + 1].strip()
                    and (
                        paragraphs[i + 1].strip()[0].islower()
                        or paragraphs[i + 1].strip().startswith((",", ";", "—", "–"))
                    )
                    and not BRACKET_ONLY_RE.match(paragraphs[i + 1].strip())
                    and not GAME_STAT_LINE_RE.search(curr)
                    and not SYSTEM_PROMPT_RE.search(curr)
                ):
                    curr = f"{curr} {paragraphs[i + 1].strip()}"
                    i += 2
                    while i < n and (
                        paragraphs[i].strip()
                        and (
                            paragraphs[i].strip()[0].islower()
                            or paragraphs[i].strip().startswith((",", ";", "—", "–"))
                        )
                    ):
                        curr = f"{curr} {paragraphs[i].strip()}"
                        i += 1
                    stitched.append(curr)
                    continue

            stitched.append(curr)
            i += 1
        return stitched

    @classmethod
    def consolidate_contiguous_system_prompts(
        cls,
        segments: list[ParsedSegment],
        max_words: int = 45,
        max_chars: int = 250,
    ) -> list[ParsedSegment]:
        """
        Consolidate consecutive system/stat lines (e.g. short status windows, skill trees,
        box-drawing menus) into coherent multi-line system prompt segments capped to prevent
        TTS hallucinations on long stat dumps.
        Only consolidates clusters that contain game stat / box-drawing markers.
        """
        if not segments:
            return []

        def flush_cluster(cluster: list[ParsedSegment]) -> list[ParsedSegment]:
            if not cluster:
                return []
            if len(cluster) == 1:
                return cluster
            # Only consolidate multi-line clusters if at least one line has game stat / box-drawing symbols
            has_stat_marker = any(bool(GAME_STAT_LINE_RE.search(s.text)) for s in cluster)
            if not has_stat_marker:
                return cluster

            merged_text = "\n".join(s.text.strip() for s in cluster if s.text.strip())
            return [
                ParsedSegment(
                    text=merged_text,
                    is_dialogue=False,
                    delivery_type="system_prompt",
                    speaker="System / Interface",
                    speaker_gender="neutral",
                )
            ]

        consolidated: list[ParsedSegment] = []
        current_sys_cluster: list[ParsedSegment] = []
        cluster_words = 0
        cluster_chars = 0

        for seg in segments:
            is_sys = (
                seg.delivery_type == "system_prompt"
                or (seg.speaker and seg.speaker.lower() in {"system / interface", "system"})
            ) and not seg.is_dialogue

            if is_sys:
                seg_text = seg.text.strip()
                seg_words = len(seg_text.split())
                seg_chars = len(seg_text)
                would_exceed = (cluster_words + seg_words > max_words) or (
                    cluster_chars + (1 if current_sys_cluster else 0) + seg_chars > max_chars
                )
                if current_sys_cluster and would_exceed:
                    consolidated.extend(flush_cluster(current_sys_cluster))
                    current_sys_cluster = [seg]
                    cluster_words = seg_words
                    cluster_chars = seg_chars
                else:
                    current_sys_cluster.append(seg)
                    cluster_words += seg_words
                    cluster_chars += (1 if len(current_sys_cluster) > 1 else 0) + seg_chars
            else:
                if current_sys_cluster:
                    consolidated.extend(flush_cluster(current_sys_cluster))
                    current_sys_cluster = []
                    cluster_words = 0
                    cluster_chars = 0
                consolidated.append(seg)

        if current_sys_cluster:
            consolidated.extend(flush_cluster(current_sys_cluster))

        return consolidated

    @classmethod
    def segment_text(cls, text: str, options: ParseOptionsSchema) -> list[ParsedSegment]:
        """
        Split a chapter's text into segments, identifying dialogue vs narration,
        detecting LitRPG/system prompts, linking split-dialogue continuations,
        and grouping conversational ping-pong dialogue chains.
        Returns a list of ParsedSegment (supports tuple unpacking (text, is_dialogue)).
        """
        text = cls.normalize_dialogue_quotes(text)
        # Normalize inline scene breaks (* * *, ***, etc.) that are glued inside text/dialogue lines
        text = re.sub(r"(?<=\S)[ \t]*(\*(?:[ \t]*\*){2,9})[ \t]*(?=\S)", r"\n\n\1\n\n", text)
        # Collapse internal double newlines inside bracketed status windows / skill cards
        text = cls.collapse_bracket_newlines(text)
        raw_paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
        paragraphs = cls.stitch_dangling_paragraphs(raw_paragraphs)

        expanded_paragraphs: list[str] = []
        for raw_p in paragraphs:
            is_bracket_enclosed = raw_p.startswith(("[", "【")) and raw_p.endswith(("]", "】"))
            if not is_bracket_enclosed and "\n" in raw_p and re.search(r"\n\s*[─—–\-]", raw_p):
                sub_lines = [
                    ln.strip() for ln in re.split(r"\n\s*(?=[─—–\-])", raw_p) if ln.strip()
                ]
                expanded_paragraphs.extend(sub_lines)
            else:
                expanded_paragraphs.append(raw_p)
        paragraphs = expanded_paragraphs
        segments: list[ParsedSegment] = []

        for raw_para in paragraphs:
            para = re.sub(r"[ \t]*\n[ \t]*", " ", raw_para).strip()
            if not para:
                continue

            # Scene break divider (* * *, *****, ••••••, etc.)
            if bool(SCENE_BREAK_RE.match(para)):
                segments.append(
                    ParsedSegment(
                        text=para,
                        is_dialogue=False,
                        delivery_type="narration",
                        speaker="Narrator",
                        speaker_gender="neutral",
                    )
                )
                continue

            # Translator notes & bare footnote markers take precedence over short bracket system prompts
            if bool(TRANSLATOR_NOTE_RE.search(para)) or bool(FOOTNOTE_MARKER_RE.match(para)):
                segments.append(
                    ParsedSegment(
                        text=para,
                        is_dialogue=False,
                        delivery_type="narration",
                        speaker="Narrator",
                        speaker_gender="neutral",
                    )
                )
                continue

            # A paragraph is a system prompt if it has explicit LitRPG headers, multi-line game stat markers,
            # bracketed system announcements, nested [System: ...] blocks, or description headers:
            has_speech_marks = bool(QUOTE_SPAN_RE.search(para)) or cls.is_dash_dialogue(para)
            is_start_dialogue = bool(re.match(r'^[ \t]*["“「『─—–\-]', para))
            is_desc_header = bool(LITRPG_DESCRIPTION_HEADER_RE.match(para))
            is_stat_start = bool(GAME_STAT_LINE_RE.match(para)) and not is_start_dialogue
            is_sys_start = (
                bool(SYSTEM_PROMPT_RE.match(para))
                or cls.is_balanced_system_bracket_block(raw_para.strip())
                or cls.is_short_bracket_system_prompt(para)
                or cls.is_angle_bracket_system_prompt(para)
            ) and not is_start_dialogue

            is_para_sys = (
                is_desc_header
                or is_stat_start
                or is_sys_start
                or (
                    not has_speech_marks
                    and (
                        bool(SYSTEM_PROMPT_RE.search(para))
                        or cls.is_short_bracket_system_prompt(para)
                        or cls.is_angle_bracket_system_prompt(para)
                        or bool(GAME_STAT_LINE_RE.search(para))
                    )
                )
            )
            if is_para_sys:
                # Preserve internal `\n` on system blocks, strip `[System:` figurehead + outer `]`,
                # and split any oversized block (> 200 chars) into multiple <= 200-char system_prompt segments.
                clean_sys = cls.strip_system_figurehead(raw_para.strip())
                for sys_chunk in cls.split_system_prompt_chunks(clean_sys, max_chars=200):
                    segments.append(
                        ParsedSegment(
                            text=sys_chunk,
                            is_dialogue=False,
                            delivery_type="system_prompt",
                            speaker="System / Interface",
                            speaker_gender="neutral",
                        )
                    )
                continue

            if not options.separate_sentence_wise:
                protected, _ = cls.protect_contractions(para)
                protected, _ = cls.protect_inline_single_quotes(protected)
                protected, _ = cls.protect_inline_brackets(protected)
                is_diag = (
                    bool(QUOTE_SPAN_RE.search(protected))
                    or bool(cls.split_unclosed_opening_quote(protected))
                    or cls.is_dash_dialogue(para)
                )
                is_single = bool(
                    re.match(r"^['‘\u2018].+['’\u2019][.?!]?$", para)
                    or re.match(r"^['‘\u2018].+[.?!]['’\u2019]$", para)
                )
                has_tag = bool(cls.has_speech_tag(para)) if is_single else False
                is_thought = is_single and not has_tag
                segments.append(
                    ParsedSegment(
                        text=para,
                        is_dialogue=is_diag,
                        delivery_type="internal_thought"
                        if is_thought
                        else ("dialogue" if is_diag else "narration"),
                        is_internal_thought=is_thought,
                        speaker="Narrator" if not is_diag else None,
                        speaker_gender="neutral" if not is_diag else None,
                    )
                )
                continue

            # Split paragraph into dialogue parts (quoted) and narration parts
            protected_contractions, mapping_contractions = cls.protect_contractions(para)
            protected_quotes, mapping_inline = cls.protect_inline_single_quotes(
                protected_contractions
            )
            protected, mapping_brackets = cls.protect_inline_brackets(protected_quotes)
            parts = QUOTE_SPAN_RE.split(protected)
            para_segments: list[ParsedSegment] = []

            for part in parts:
                clean_part = cls.restore_inline_brackets(part.strip(), mapping_brackets)
                clean_part = cls.restore_inline_single_quotes(clean_part, mapping_inline)
                clean_part = cls.restore_contractions(clean_part, mapping_contractions)
                if not clean_part:
                    continue

                prot_clean, _ = cls.protect_contractions(clean_part)
                prot_clean, _ = cls.protect_inline_single_quotes(prot_clean)
                prot_clean, _ = cls.protect_inline_brackets(prot_clean)
                is_quoted = bool(QUOTE_SPAN_RE.fullmatch(prot_clean))
                is_dialogue_silence = bool(re.fullmatch(r'["“][.…]*["”]|\[[.…]*\]', clean_part))

                # Discard orphan quote debris or stray punctuation without alphanumeric content
                if not re.search(r"\w", clean_part) and not is_dialogue_silence:
                    continue

                if is_quoted:
                    is_sys = (
                        bool(SYSTEM_PROMPT_RE.search(clean_part))
                        or cls.is_short_bracket_system_prompt(clean_part)
                        or bool(GAME_STAT_LINE_RE.search(clean_part))
                    )
                    is_tn = bool(TRANSLATOR_NOTE_RE.search(clean_part)) or bool(
                        FOOTNOTE_MARKER_RE.match(clean_part)
                    )
                    is_single_quote = bool(
                        re.match(r"^['‘\u2018].+['’\u2019][.?!]?$", clean_part)
                        or re.match(r"^['‘\u2018].+[.?!]['’\u2019]$", clean_part)
                    )
                    has_speech_tag = bool(cls.has_speech_tag(para)) if is_single_quote else False
                    is_thought = is_single_quote and not has_speech_tag

                    if is_tn:
                        para_segments.append(
                            ParsedSegment(
                                text=clean_part,
                                is_dialogue=False,
                                delivery_type="narration",
                                speaker="Narrator",
                                speaker_gender="neutral",
                            )
                        )
                    elif is_sys:
                        for sys_chunk in cls.split_system_prompt_chunks(
                            cls.strip_system_figurehead(clean_part), max_chars=200
                        ):
                            para_segments.append(
                                ParsedSegment(
                                    text=sys_chunk,
                                    is_dialogue=False,
                                    delivery_type="system_prompt",
                                    speaker="System / Interface",
                                    speaker_gender="neutral",
                                )
                            )
                    elif is_thought:
                        para_segments.append(
                            ParsedSegment(
                                text=clean_part,
                                is_dialogue=True,
                                delivery_type="internal_thought",
                                is_internal_thought=True,
                            )
                        )
                    else:
                        para_segments.append(
                            ParsedSegment(
                                text=clean_part,
                                is_dialogue=True,
                                delivery_type="dialogue",
                            )
                        )
                else:
                    # Check for unclosed opening double quote (multi-paragraph spoken dialogue convention)
                    unclosed_split = cls.split_unclosed_opening_quote(part.strip())
                    unclosed_dialogue_tail: str | None = None
                    if unclosed_split is not None:
                        raw_before, raw_tail = unclosed_split
                        clean_part = cls.restore_inline_brackets(raw_before, mapping_brackets)
                        clean_part = cls.restore_inline_single_quotes(clean_part, mapping_inline)
                        clean_part = cls.restore_contractions(
                            clean_part, mapping_contractions
                        ).strip()
                        tail_restored = cls.restore_inline_brackets(raw_tail, mapping_brackets)
                        tail_restored = cls.restore_inline_single_quotes(
                            tail_restored, mapping_inline
                        )
                        tail_restored = cls.restore_contractions(
                            tail_restored, mapping_contractions
                        ).strip()
                        if tail_restored and re.search(r"\w", tail_restored):
                            unclosed_dialogue_tail = tail_restored

                    sentences = cls.split_sentence_fragments(clean_part) if clean_part else []
                    for s in sentences:
                        s_clean = s.strip()
                        if not s_clean:
                            continue
                        if not re.search(r"\w", s_clean) and not is_dialogue_silence:
                            continue

                        is_sys = (
                            bool(SYSTEM_PROMPT_RE.search(s_clean))
                            or cls.is_short_bracket_system_prompt(s_clean)
                            or cls.is_angle_bracket_system_prompt(s_clean)
                            or bool(GAME_STAT_LINE_RE.search(s_clean))
                        )
                        is_tn = bool(TRANSLATOR_NOTE_RE.search(s_clean))
                        is_dash_diag = cls.is_dash_dialogue(s_clean) or (
                            cls.is_dash_dialogue(para) and not bool(QUOTE_SPAN_RE.search(para))
                        )

                        if is_tn:
                            para_segments.append(
                                ParsedSegment(
                                    text=s_clean,
                                    is_dialogue=False,
                                    delivery_type="narration",
                                    speaker="Narrator",
                                    speaker_gender="neutral",
                                )
                            )
                        elif is_sys:
                            for sys_chunk in cls.split_system_prompt_chunks(
                                cls.strip_system_figurehead(s_clean), max_chars=200
                            ):
                                para_segments.append(
                                    ParsedSegment(
                                        text=sys_chunk,
                                        is_dialogue=False,
                                        delivery_type="system_prompt",
                                        speaker="System / Interface",
                                        speaker_gender="neutral",
                                    )
                                )
                        elif is_dash_diag:
                            para_segments.append(
                                ParsedSegment(
                                    text=s_clean,
                                    is_dialogue=True,
                                    delivery_type="dialogue",
                                )
                            )
                        else:
                            para_segments.append(
                                ParsedSegment(
                                    text=s_clean,
                                    is_dialogue=False,
                                    delivery_type="narration",
                                    speaker="Narrator",
                                    speaker_gender="neutral",
                                )
                            )

                    if unclosed_dialogue_tail:
                        para_segments.append(
                            ParsedSegment(
                                text=unclosed_dialogue_tail,
                                is_dialogue=True,
                                delivery_type="dialogue",
                            )
                        )

            # Detect split dialogue within this paragraph
            # e.g., Quote 1 (starts_phrase) -> Interstitial Narration (1 or more sentences) -> Quote 2 (completes_phrase)
            idx = 0
            while idx < len(para_segments) - 1:
                p0 = para_segments[idx]
                if not p0.is_dialogue:
                    idx += 1
                    continue

                # Look ahead for the resuming dialogue quote in the same paragraph (up to 4 intervening narration sentences)
                target_idx = None
                for j in range(idx + 1, min(len(para_segments), idx + 5)):
                    cand = para_segments[j]
                    if cand.is_dialogue:
                        target_idx = j
                        break
                    # Only neutral narration can serve as interstitial beat
                    if cand.delivery_type != "narration":
                        break

                if target_idx is not None and target_idx > idx + 1:
                    interstitial_beats = para_segments[idx + 1 : target_idx]
                    target_seg = para_segments[target_idx]

                    p0_tail = p0.text.rstrip("\"'”’』」 ").rstrip()
                    p0_ends_non_terminal = p0_tail.endswith((",", "—", "–", "...", ";", ":", "-"))
                    total_inter_words = sum(len(s.text.split()) for s in interstitial_beats)
                    # Short narrative action beats within same paragraph (max 50 words across beats)
                    beats_are_short = total_inter_words <= 50
                    last_beat_ends_stop = interstitial_beats[-1].text.rstrip().endswith(("!", "?"))

                    if (p0_ends_non_terminal or beats_are_short) and not last_beat_ends_stop:
                        turn_id = str(uuid.uuid4())
                        p0.continuation_type = "starts_phrase"
                        p0.parent_turn_id = turn_id

                        for b in interstitial_beats:
                            b.continuation_type = "interstitial_beat"
                            b.parent_turn_id = turn_id

                        target_seg.continuation_type = "completes_phrase"
                        target_seg.parent_turn_id = turn_id

                        idx = target_idx
                        continue

                idx += 1

            segments.extend(para_segments)

        # Consolidate consecutive system/stat lines (e.g. status windows, skill trees)
        # into coherent multi-line system prompt segments:
        segments = cls.consolidate_contiguous_system_prompts(segments)

        # Detect dialogue chains (Ping-Pong Groups) across chapter segments:
        # Sequences of >= 3 dialogue lines
        chain_segments: list[ParsedSegment] = []
        dialogue_in_chain_count = 0

        for seg in segments:
            if seg.is_dialogue:
                chain_segments.append(seg)
                dialogue_in_chain_count += 1
            elif seg.continuation_type == "interstitial_beat":
                chain_segments.append(seg)
            elif seg.delivery_type == "narration" and len(seg.text.split()) <= 10:
                chain_segments.append(seg)
            else:
                if dialogue_in_chain_count >= 3:
                    chain_id = str(uuid.uuid4())
                    for s in chain_segments:
                        if s.is_dialogue:
                            s.dialogue_chain_id = chain_id
                chain_segments = []
                dialogue_in_chain_count = 0

        if dialogue_in_chain_count >= 3:
            chain_id = str(uuid.uuid4())
            for s in chain_segments:
                if s.is_dialogue:
                    s.dialogue_chain_id = chain_id

        return segments

    @staticmethod
    def compute_batch_number(chapter_number: int) -> int:
        """
        Compute the 10-chapter chunk batch index.
        Prologue/front matter (chapter 0) is included in Batch 1.
        Chapters 1-10 -> Batch 1.
        Chapters 11-20 -> Batch 2.
        Chapters 21-30 -> Batch 3, etc.
        """
        if chapter_number <= 0:
            return 1
        return ((chapter_number - 1) // 10) + 1

    @classmethod
    def parse_raw_text_into_chapters(
        cls,
        raw_text: str,
        options: ParseOptionsSchema,
    ) -> list[dict[str, Any]]:
        """Split clean text into chapters using chapter heading detection."""
        cleaned = cls.clean_text(raw_text, options)

        if not options.detect_chapter_headings:
            return [
                {
                    "number": 1,
                    "title": "Chapter 1",
                    "text": cleaned,
                }
            ]

        # Regex for common chapter headings across markdown, web novels, and standard manuscripts:
        # Handles:
        # - Markdown headers: # Chapter 1, ## Chapter 2, ### Chapter 3
        # - Wiki / decorative headers: === Chapter 10: Title ===, --- Chapter 1 ---, *** Chapter 1 ***, ~~~ Chapter 1 ~~~
        # - Bracketed / enclosed: [Chapter 10], 【Chapter 10】, (Chapter 10)
        # - Subtitled / numbered: Chapter 10: A Failure in Class S (three), Chapter 10 - Title, Chapter 10 (three)
        # - Abbreviations: Ch. 1, Ch. 10
        # - Standard forms: Chapter 1, Chapter One, Chapter X
        # - Prologues & Epilogues: Prologue, Epilogue, Prologue [one], Prologue [1]
        # - Standalone numbered chapters: 1. A Failure in Class S
        chapter_regex = re.compile(
            r"^[ \t]*"
            r"(?:[#=\-~*_]{1,6}\s*)?"  # Leading decorators like ===, ###, ---, ***, ~~~
            r"(?:"
            r"(?:"
            + _VOLUME_PREFIX_SRC
            + r")?(?:\[|【|\()?\s*Chapter\s+(?:[0-9IVXLCDM]+|[A-Za-z]+)(?:\s*[:\-–—\.]\s*[^\n]{1,150}|\s*\(.*?\))?(?:\s*(?:\]|】|\)))?"
            r"|(?:"
            + _VOLUME_PREFIX_SRC
            + r")?(?:\[|【|\()?\s*Ch\.?\s*[0-9]+(?:\s*[:\-–—\.]\s*[^\n]{1,150})?(?:\s*(?:\]|】|\)))?"
            r"|(?:" + _VOLUME_PREFIX_SRC + r")?Episode\s+[0-9]+(?:\s*[:\-–—\.]\s*[^\n]{1,150})?"
            r"|(?:"
            + _VOLUME_PREFIX_SRC
            + r")?Prologue(?:\s*[:\-–—\.]\s*[^\n]{1,150}|\s*\[.*?\]|\s*\(.*?\))?"
            r"|(?:"
            + _VOLUME_PREFIX_SRC
            + r")?Epilogue(?:\s*[:\-–—\.]\s*[^\n]{1,150}|\s*\[.*?\]|\s*\(.*?\))?"
            r"|Front\s+Matter"
            r"|(?:"
            + _VOLUME_PREFIX_SRC
            + r")?(?:\[|【|\()?\s*Side\s+Story\s+(?:[0-9IVXLCDM]+|[A-Za-z]+)(?:\s*[:\-–—\.]\s*[^\n]{1,150}|\s*\(.*?\))?(?:\s*(?:\]|】|\)))?"
            r"|(?<!\[)\b[0-9]{1,3}\.\s+[A-Z][^\n]{1,150}"
            r")"
            r"(?:\s*[#=\-~*_]{1,6})?"  # Trailing decorators like ===, ---, ***
            r"[ \t]*$",
            re.IGNORECASE | re.MULTILINE,
        )

        matches = list(chapter_regex.finditer(cleaned))
        if not matches:
            return [
                {
                    "number": 1,
                    "title": "Chapter 1",
                    "text": cleaned,
                }
            ]

        chapters: list[dict[str, Any]] = []

        # If there is content before the first matched heading, capture it as front matter
        if matches[0].start() > 0:
            pre_text = cleaned[: matches[0].start()].strip()
            if pre_text:
                chapters.append(
                    {
                        "number": 0,
                        "title": "Front matter",
                        "text": pre_text,
                    }
                )

        for i, match in enumerate(matches):
            raw_title = match.group(0).strip()
            # Clean decorators: leading/trailing hashes, equals, dashes, tildes, asterisks, underscores
            title = re.sub(r"^[#=\-~*_\s]+|[#=\-~*_\s]+$", "", raw_title).strip()
            # Strip leading volume/book/part/arc prefix (e.g. "Vol 2. Chapter 1: ..." -> "Chapter 1: ...")
            title = STRIP_VOLUME_PREFIX_RE.sub("", title).strip()
            # Defense-in-depth: If title has multiple lines or exceeds 200 chars, truncate gracefully
            if "\n" in title:
                title = title.split("\n", 1)[0].strip()
            if len(title) > 200:
                title = title[:197].rstrip() + "..."
            if not title:
                title = f"Chapter {len(chapters) + 1}"

            start_pos = match.end()
            end_pos = matches[i + 1].start() if i + 1 < len(matches) else len(cleaned)
            chapter_text = cleaned[start_pos:end_pos].strip()

            chapters.append(
                {
                    "number": len(chapters)
                    + (1 if not any(c["number"] == 0 for c in chapters) else 0),
                    "title": title,
                    "text": chapter_text or title,
                }
            )

        return chapters

    @classmethod
    def extract_explicit_chapter_number(cls, title: str | None) -> int | None:
        """
        Extract an explicit integer chapter number from a heading such as:
        'Chapter 2883: Title', 'Ch. 2883 - Title', 'Episode 42', or '2883. Title'.
        Returns None for unnumbered headings (Prologue, Epilogue, Front matter, etc.).
        """
        if not title:
            return None
        cleaned = STRIP_VOLUME_PREFIX_RE.sub("", title.strip()).strip()
        m = re.match(
            r"^(?:\[|【|\()?\s*(?:Chapter|Ch\.?|Episode|Ep\.?)\s*#?\s*(\d{1,6})\b",
            cleaned,
            re.IGNORECASE,
        )
        if m:
            return int(m.group(1))
        m_num = re.match(r"^(\d{1,6})\s*[\.:\-–—]\s+\S", cleaned)
        if m_num:
            return int(m_num.group(1))
        return None

    @classmethod
    async def get_attachment_chapter_data(
        cls,
        attachment: Any,
        options: ParseOptionsSchema,
    ) -> list[dict[str, Any]]:
        """
        Load any uploaded manuscript attachment and parse it into structured chapters.
        Raises ValidationError if attachment is missing, empty, or unreadable.
        """
        from app.services.attachment import AttachmentService

        if not attachment:
            raise ValidationError("No manuscript file has been provided.")

        content_bytes = await AttachmentService.get_attachment_bytes(attachment)
        if not content_bytes or len(content_bytes) == 0:
            raise ValidationError("The attached manuscript file is empty.")

        filename = attachment.filename or "manuscript.txt"
        raw_text = cls.read_manuscript_bytes(content_bytes, filename)
        if not raw_text.strip():
            raise ValidationError(f"Could not extract any readable text from '{filename}'.")

        chapters = cls.parse_raw_text_into_chapters(raw_text, options)
        if not chapters:
            raise ValidationError("No chapters could be parsed from the manuscript.")

        return chapters

    @classmethod
    async def get_project_chapter_data(
        cls,
        project: ProjectModel,
        options: ParseOptionsSchema,
    ) -> list[dict[str, Any]]:
        """
        Locates the project's source file and parses it into structured chapters.
        Raises ValidationError if manuscript is missing, empty, or unreadable.
        """
        if not project.manuscript_attachment:
            raise ValidationError("No manuscript file has been uploaded for this project.")

        return await cls.get_attachment_chapter_data(project.manuscript_attachment, options)
