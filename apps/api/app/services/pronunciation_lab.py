from __future__ import annotations

import asyncio
import base64
import hashlib
import re
import uuid
from collections import OrderedDict
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal
from xml.etree import ElementTree as ET

from app.core.tts_catalog import TTS_MODELS_CATALOG
from app.db.session import get_session_factory
from app.models.chapter import ChapterModel, ScriptSegmentModel
from app.models.character import CharacterModel
from app.models.project import ProjectModel
from app.models.pronunciation import PronunciationRuleModel
from app.models.pronunciation_lab import (
    GlossaryEntryModel,
    ProjectGlossaryLinkModel,
    PronunciationAuditJobModel,
    PronunciationGlossaryModel,
)
from app.schemas.pronunciation_lab import (
    AuditApplyRequest,
    AuditApplyResponse,
    AuditBulkApproveRequest,
    AuditCandidateItem,
    AuditItemDecisionRequest,
    AuditJobResponse,
    EngineAuditionClip,
    G2PInspectResponse,
    G2PTokenInfo,
    GlossaryAttachRequest,
    GlossaryCreateSchema,
    GlossaryEntryCreateSchema,
    GlossaryEntryResponse,
    GlossaryEntryUpdateSchema,
    GlossaryImportRequest,
    GlossaryResponse,
    GlossaryUpdateSchema,
    NovelAuditStartRequest,
    PronunciationAuditionRequest,
    PronunciationAuditionResponse,
    PronunciationCandidateOption,
    PronunciationSuggestRequest,
    PronunciationSuggestResponse,
)
from app.services.llm_client import StructuredLLMClient
from app.services.pronunciation import (
    FICTION_STARTER_PACK,
    KOKORO_PRONUNCIATION_FIXES,
)
from app.services.speech import generate_segment_take_wav
from novelova_core.exceptions import NotFoundError
from novelova_core.logging import setup_logger
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

logger = setup_logger("novelova.pronunciation_lab")

# ── Known Dictionaries & Phonetic Tables ─────────────────────────────────────

_KNOWN_FIXES_MAP: dict[str, str] = {
    **{w.lower(): r for w, r in FICTION_STARTER_PACK},
    **{w.lower(): r for w, r in KOKORO_PRONUNCIATION_FIXES},
}

# Common English heteronyms that TTS engines frequently misread without context
ENGLISH_HETERONYMS: dict[str, list[str]] = {
    "read": ["reed (present)", "red (past)"],
    "tear": ["teer (cry)", "tair (rip)"],
    "lead": ["leed (guide)", "led (metal)"],
    "wind": ["wihnd (breeze)", "wynd (twist)"],
    "bow": ["boh (weapon/ribbon)", "bau (bend)"],
    "live": ["lihv (reside)", "lyv (alive)"],
    "wound": ["woond (injury)", "wownd (coiled)"],
    "minute": ["min-it (time)", "my-nyoot (tiny)"],
    "bass": ["bays (music)", "bas (fish)"],
    "dove": ["duv (bird)", "dohv (past of dive)"],
    "row": ["roh (line/paddle)", "rau (argument)"],
    "close": ["klohs (near)", "klohz (shut)"],
    "desert": ["dez-ert (sand)", "dih-zert (abandon)"],
    "polish": ["pah-lish (shine)", "poh-lish (Poland)"],
    "present": ["prez-ent (gift/now)", "prih-zent (show)"],
    "record": ["rek-ord (noun)", "rih-kord (verb)"],
    "object": ["ob-jekt (thing)", "ub-jekt (protest)"],
    "content": ["kon-tent (inside)", "kun-tent (satisfied)"],
    "resume": ["rih-zoom (continue)", "rez-oo-may (CV)"],
    "refuse": ["rih-fyooz (decline)", "ref-yoos (trash)"],
    "sow": ["soh (plant)", "sau (pig)"],
    "sewer": ["soo-er (drain)", "soh-er (tailor)"],
    "invalid": ["in-val-id (void)", "in-vuh-lid (sick)"],
    "console": ["kon-sohl (panel)", "kun-sohl (comfort)"],
    "entrance": ["en-trans (door)", "en-transs (mesmerize)"],
    "project": ["proj-ekt (plan)", "pruh-jekt (throw)"],
    "rebel": ["reb-el (noun)", "rih-bel (verb)"],
    "separate": ["sep-rit (adj)", "sep-uh-rayt (verb)"],
    "alternate": ["awl-ter-nit (adj)", "awl-ter-nayt (verb)"],
    "contract": ["kon-trakt (deal)", "kun-trakt (shrink)"],
    "produce": ["proh-doos (veg)", "pruh-doos (make)"],
}

# Fallback common English vocabulary (augmented by /usr/share/dict/words if present)
_CORE_ENGLISH_WORDS: frozenset[str] = frozenset(
    {
        "a",
        "about",
        "above",
        "across",
        "after",
        "again",
        "against",
        "all",
        "almost",
        "alone",
        "along",
        "already",
        "also",
        "although",
        "always",
        "am",
        "among",
        "an",
        "and",
        "another",
        "any",
        "anyone",
        "anything",
        "are",
        "around",
        "as",
        "ask",
        "asked",
        "at",
        "away",
        "back",
        "bad",
        "be",
        "became",
        "because",
        "become",
        "been",
        "before",
        "began",
        "behind",
        "being",
        "believe",
        "below",
        "beneath",
        "beside",
        "best",
        "better",
        "between",
        "beyond",
        "big",
        "black",
        "blood",
        "blue",
        "body",
        "book",
        "both",
        "boy",
        "break",
        "breath",
        "bright",
        "bring",
        "broken",
        "brother",
        "brought",
        "brown",
        "build",
        "burn",
        "burning",
        "but",
        "by",
        "call",
        "called",
        "came",
        "can",
        "cannot",
        "chapter",
        "child",
        "children",
        "city",
        "clear",
        "cold",
        "come",
        "coming",
        "could",
        "couldn",
        "course",
        "dark",
        "darkness",
        "day",
        "days",
        "dead",
        "death",
        "deep",
        "did",
        "didn",
        "die",
        "died",
        "different",
        "do",
        "does",
        "doesn",
        "doing",
        "done",
        "door",
        "down",
        "dragon",
        "dream",
        "dropped",
        "during",
        "each",
        "earth",
        "easy",
        "edge",
        "either",
        "else",
        "empty",
        "end",
        "enemy",
        "energy",
        "enough",
        "entered",
        "entire",
        "even",
        "evening",
        "ever",
        "every",
        "everyone",
        "everything",
        "eye",
        "eyes",
        "face",
        "fact",
        "fall",
        "fallen",
        "falling",
        "family",
        "far",
        "fast",
        "father",
        "fear",
        "feel",
        "feeling",
        "feet",
        "fell",
        "felt",
        "few",
        "field",
        "fight",
        "fighting",
        "figure",
        "filled",
        "final",
        "finally",
        "find",
        "fine",
        "finger",
        "fingers",
        "fire",
        "first",
        "five",
        "flame",
        "flash",
        "floor",
        "follow",
        "followed",
        "foot",
        "for",
        "force",
        "forest",
        "forget",
        "form",
        "forward",
        "found",
        "four",
        "free",
        "friend",
        "friends",
        "from",
        "front",
        "full",
        "further",
        "future",
        "game",
        "gate",
        "gave",
        "gaze",
        "get",
        "getting",
        "girl",
        "give",
        "given",
        "glance",
        "glass",
        "go",
        "god",
        "gods",
        "going",
        "gold",
        "golden",
        "gone",
        "good",
        "got",
        "great",
        "green",
        "ground",
        "group",
        "grow",
        "growing",
        "guard",
        "had",
        "hadn",
        "hair",
        "half",
        "hall",
        "hand",
        "hands",
        "happen",
        "happened",
        "happy",
        "hard",
        "has",
        "hasn",
        "have",
        "haven",
        "having",
        "he",
        "head",
        "hear",
        "heard",
        "heart",
        "heat",
        "heaven",
        "heavy",
        "held",
        "hell",
        "hello",
        "help",
        "her",
        "here",
        "herself",
        "high",
        "hill",
        "him",
        "himself",
        "his",
        "hit",
        "hold",
        "holding",
        "home",
        "hope",
        "horse",
        "hour",
        "hours",
        "house",
        "how",
        "however",
        "huge",
        "human",
        "hundred",
        "i",
        "ice",
        "idea",
        "if",
        "imagine",
        "immediately",
        "important",
        "in",
        "indeed",
        "inside",
        "instead",
        "into",
        "iron",
        "is",
        "isn",
        "it",
        "its",
        "itself",
        "just",
        "keep",
        "keeping",
        "kept",
        "kill",
        "killed",
        "kind",
        "king",
        "kingdom",
        "knew",
        "knight",
        "know",
        "knowing",
        "known",
        "knows",
        "lady",
        "land",
        "large",
        "last",
        "late",
        "later",
        "laugh",
        "laughed",
        "lay",
        "leaned",
        "learn",
        "least",
        "leave",
        "leaving",
        "left",
        "leg",
        "legs",
        "less",
        "let",
        "level",
        "life",
        "lifted",
        "light",
        "like",
        "likely",
        "line",
        "lips",
        "listen",
        "little",
        "living",
        "ll",
        "long",
        "longer",
        "look",
        "looked",
        "looking",
        "looks",
        "lord",
        "lose",
        "lost",
        "lot",
        "loud",
        "love",
        "low",
        "lower",
        "luck",
        "made",
        "magic",
        "magical",
        "make",
        "making",
        "man",
        "mana",
        "many",
        "mark",
        "master",
        "matter",
        "may",
        "maybe",
        "me",
        "mean",
        "meaning",
        "meant",
        "meet",
        "memory",
        "men",
        "met",
        "metal",
        "middle",
        "might",
        "mind",
        "mine",
        "moment",
        "moments",
        "money",
        "monster",
        "monsters",
        "month",
        "moon",
        "more",
        "morning",
        "most",
        "mother",
        "mountain",
        "mouth",
        "move",
        "moved",
        "movement",
        "moving",
        "much",
        "must",
        "my",
        "myself",
        "name",
        "narrow",
        "near",
        "nearly",
        "neck",
        "need",
        "needed",
        "needs",
        "neither",
        "never",
        "new",
        "next",
        "night",
        "nine",
        "no",
        "nobody",
        "nodded",
        "noise",
        "none",
        "nor",
        "normal",
        "north",
        "not",
        "nothing",
        "noticed",
        "now",
        "number",
        "of",
        "off",
        "offered",
        "often",
        "oh",
        "okay",
        "old",
        "on",
        "once",
        "one",
        "ones",
        "only",
        "onto",
        "open",
        "opened",
        "or",
        "order",
        "other",
        "others",
        "our",
        "ourselves",
        "out",
        "outside",
        "over",
        "own",
        "pain",
        "pale",
        "palm",
        "part",
        "pass",
        "passed",
        "past",
        "path",
        "pause",
        "paused",
        "pay",
        "people",
        "perhaps",
        "person",
        "pick",
        "picked",
        "piece",
        "place",
        "plan",
        "play",
        "please",
        "point",
        "pointed",
        "position",
        "possible",
        "power",
        "powerful",
        "prepared",
        "presence",
        "pretty",
        "prince",
        "princess",
        "probably",
        "problem",
        "pulled",
        "pure",
        "pushed",
        "put",
        "queen",
        "question",
        "quick",
        "quickly",
        "quiet",
        "quietly",
        "quite",
        "rain",
        "raised",
        "ran",
        "rank",
        "rather",
        "re",
        "reach",
        "reached",
        "ready",
        "real",
        "realized",
        "really",
        "reason",
        "red",
        "remain",
        "remained",
        "remember",
        "replied",
        "rest",
        "return",
        "returned",
        "right",
        "ring",
        "rise",
        "rising",
        "river",
        "road",
        "roar",
        "rock",
        "room",
        "rose",
        "round",
        "royal",
        "run",
        "running",
        "s",
        "safe",
        "said",
        "same",
        "sat",
        "save",
        "saw",
        "say",
        "saying",
        "says",
        "school",
        "scream",
        "screamed",
        "sea",
        "search",
        "seat",
        "second",
        "seconds",
        "secret",
        "see",
        "seeing",
        "seem",
        "seemed",
        "seems",
        "seen",
        "self",
        "send",
        "sense",
        "sent",
        "serious",
        "servant",
        "set",
        "seven",
        "several",
        "shadow",
        "shadows",
        "shake",
        "shall",
        "shape",
        "sharp",
        "she",
        "shield",
        "ship",
        "shock",
        "shook",
        "short",
        "shot",
        "should",
        "shoulder",
        "shoulders",
        "shouldn",
        "shouted",
        "show",
        "showed",
        "shut",
        "side",
        "sighed",
        "sight",
        "sign",
        "silence",
        "silent",
        "silver",
        "simple",
        "simply",
        "since",
        "single",
        "sir",
        "sister",
        "sit",
        "sitting",
        "situation",
        "six",
        "size",
        "skill",
        "skills",
        "skin",
        "sky",
        "sleep",
        "slightly",
        "slow",
        "slowly",
        "small",
        "smile",
        "smiled",
        "smoke",
        "snow",
        "so",
        "soft",
        "softly",
        "soldier",
        "soldiers",
        "some",
        "somebody",
        "somehow",
        "someone",
        "something",
        "sometimes",
        "somewhere",
        "son",
        "soon",
        "sorry",
        "sort",
        "soul",
        "sound",
        "south",
        "space",
        "speak",
        "speaking",
        "special",
        "speed",
        "spell",
        "spells",
        "spent",
        "spirit",
        "spoke",
        "spoken",
        "spot",
        "spread",
        "stand",
        "standing",
        "star",
        "stared",
        "stars",
        "start",
        "started",
        "state",
        "status",
        "stay",
        "stayed",
        "steel",
        "step",
        "stepped",
        "steps",
        "still",
        "stone",
        "stood",
        "stop",
        "stopped",
        "storm",
        "story",
        "straight",
        "strange",
        "street",
        "strength",
        "strike",
        "strong",
        "stronger",
        "struck",
        "student",
        "students",
        "stuff",
        "sudden",
        "suddenly",
        "sun",
        "sure",
        "surface",
        "surprised",
        "survive",
        "sword",
        "swords",
        "system",
        "t",
        "table",
        "take",
        "taken",
        "taking",
        "talk",
        "talking",
        "tall",
        "target",
        "team",
        "teeth",
        "tell",
        "telling",
        "ten",
        "terrible",
        "than",
        "thank",
        "thanks",
        "that",
        "the",
        "their",
        "them",
        "themselves",
        "then",
        "there",
        "these",
        "they",
        "thick",
        "thin",
        "thing",
        "things",
        "think",
        "thinking",
        "third",
        "this",
        "those",
        "though",
        "thought",
        "thoughts",
        "thousand",
        "three",
        "throat",
        "through",
        "throw",
        "threw",
        "thrown",
        "thus",
        "time",
        "times",
        "tiny",
        "tired",
        "to",
        "today",
        "together",
        "told",
        "tomorrow",
        "tone",
        "too",
        "took",
        "top",
        "touch",
        "touched",
        "toward",
        "towards",
        "tower",
        "town",
        "training",
        "tree",
        "trees",
        "tried",
        "trouble",
        "true",
        "truly",
        "trust",
        "truth",
        "try",
        "trying",
        "turn",
        "turned",
        "turning",
        "twenty",
        "two",
        "type",
        "under",
        "understand",
        "understood",
        "unfortunately",
        "unless",
        "until",
        "up",
        "upon",
        "us",
        "use",
        "used",
        "useful",
        "using",
        "usual",
        "usually",
        "ve",
        "very",
        "village",
        "vision",
        "voice",
        "voices",
        "wait",
        "waited",
        "waiting",
        "walk",
        "walked",
        "walking",
        "wall",
        "walls",
        "want",
        "wanted",
        "wants",
        "war",
        "warm",
        "warning",
        "warrior",
        "was",
        "wasn",
        "watch",
        "watched",
        "watching",
        "water",
        "wave",
        "way",
        "ways",
        "we",
        "weak",
        "weapon",
        "weapons",
        "wear",
        "wearing",
        "week",
        "weeks",
        "weight",
        "welcome",
        "well",
        "went",
        "were",
        "weren",
        "west",
        "what",
        "whatever",
        "when",
        "whenever",
        "where",
        "wherever",
        "whether",
        "which",
        "while",
        "whispered",
        "white",
        "who",
        "whoever",
        "whole",
        "whom",
        "whose",
        "why",
        "wide",
        "wife",
        "wild",
        "will",
        "win",
        "window",
        "wing",
        "wings",
        "winter",
        "wish",
        "with",
        "within",
        "without",
        "woke",
        "wolf",
        "woman",
        "women",
        "won",
        "wonder",
        "wondered",
        "wood",
        "wooden",
        "word",
        "words",
        "work",
        "worked",
        "working",
        "world",
        "worry",
        "worse",
        "worst",
        "worth",
        "would",
        "wouldn",
        "wrong",
        "wrote",
        "yeah",
        "year",
        "years",
        "yellow",
        "yes",
        "yesterday",
        "yet",
        "you",
        "young",
        "your",
        "yours",
        "yourself",
        "zero",
    }
)

# Common Western first names & everyday proper nouns to avoid noisy false positives
_COMMON_STANDARD_NAMES: frozenset[str] = frozenset(
    {
        "adam",
        "alex",
        "alexander",
        "alice",
        "amanda",
        "andrew",
        "anna",
        "anthony",
        "arthur",
        "benjamin",
        "charles",
        "charlotte",
        "chris",
        "christian",
        "claire",
        "daniel",
        "david",
        "edward",
        "elizabeth",
        "emily",
        "emma",
        "eric",
        "ethan",
        "frank",
        "george",
        "grace",
        "hannah",
        "harry",
        "henry",
        "jack",
        "jacob",
        "james",
        "jane",
        "jason",
        "jennifer",
        "jessica",
        "john",
        "jonathan",
        "joseph",
        "julia",
        "justin",
        "kate",
        "katherine",
        "kevin",
        "laura",
        "leo",
        "liam",
        "lily",
        "lucas",
        "luke",
        "marcus",
        "maria",
        "mark",
        "martin",
        "mary",
        "matthew",
        "max",
        "michael",
        "nathan",
        "nicholas",
        "noah",
        "oliver",
        "olivia",
        "patrick",
        "paul",
        "peter",
        "philip",
        "rachel",
        "rebecca",
        "richard",
        "robert",
        "ryan",
        "sam",
        "samuel",
        "sarah",
        "scott",
        "simon",
        "sophia",
        "stephen",
        "steven",
        "susan",
        "thomas",
        "timothy",
        "tom",
        "victor",
        "victoria",
        "walter",
        "william",
        "monday",
        "tuesday",
        "wednesday",
        "thursday",
        "friday",
        "saturday",
        "sunday",
        "january",
        "february",
        "march",
        "april",
        "may",
        "june",
        "july",
        "august",
        "september",
        "october",
        "november",
        "december",
        "america",
        "american",
        "britain",
        "british",
        "china",
        "chinese",
        "earth",
        "england",
        "english",
        "europe",
        "european",
        "france",
        "french",
        "german",
        "germany",
        "india",
        "indian",
        "italy",
        "italian",
        "japan",
        "japanese",
        "korea",
        "korean",
        "london",
        "paris",
        "roman",
        "rome",
        "russia",
        "russian",
        "spain",
        "spanish",
        "tokyo",
        "york",
    }
)

_UNUSUAL_CLUSTER_RE = re.compile(
    r"(?:zh|kh|cth|xyl|ae|oe|eu|ii|uu|sz|cz|tz|q(?!u)|[bcdfghjklmnpqrstvwxyz]{4,})",
    re.IGNORECASE,
)

# Audition audio LRU cache: key -> (wav_bytes, duration_ms)
_AUDITION_CACHE: OrderedDict[str, tuple[bytes, int]] = OrderedDict()
_AUDITION_CACHE_MAX = 128


@lru_cache(maxsize=1)
def _load_english_dictionary() -> frozenset[str]:
    """Load system dictionary if available, merged with core English & standard names."""
    words: set[str] = set(_CORE_ENGLISH_WORDS) | set(_COMMON_STANDARD_NAMES)
    for dict_path in ("/usr/share/dict/words", "/usr/share/dict/american-english"):
        p = Path(dict_path)
        if p.is_file():
            try:
                with p.open("r", encoding="utf-8", errors="ignore") as fh:
                    for line in fh:
                        w = line.strip()
                        if w and w.isalpha() and w.islower():
                            words.add(w)
                logger.info(
                    "Loaded system English dictionary from %s (%d entries)", dict_path, len(words)
                )
                break
            except Exception as exc:
                logger.warning("Failed reading dictionary %s: %s", dict_path, exc)
    return frozenset(words)


def _is_standard_english_word(word: str) -> bool:
    """Return True if word (or its common English inflection) is in the standard dictionary."""
    w = word.lower().strip("'\"")
    if not w:
        return True
    if w in _KNOWN_FIXES_MAP:
        return False
    vocab = _load_english_dictionary()
    if w in vocab:
        return True
    # Strip possessive
    if w.endswith("'s") and w[:-2] in vocab:
        return True
    # Common inflections
    for suffix, replacements in (
        ("ies", ("y",)),
        ("ied", ("y",)),
        ("ing", ("", "e")),
        ("ed", ("", "e")),
        ("es", ("", "e")),
        ("s", ("",)),
        ("er", ("", "e")),
        ("est", ("", "e")),
        ("ly", ("",)),
        ("ness", ("",)),
        ("ment", ("",)),
    ):
        if len(w) > len(suffix) + 2 and w.endswith(suffix):
            stem = w[: -len(suffix)]
            for rep in replacements:
                if (stem + rep) in vocab:
                    return True
                # Doubled consonant (e.g. stopped -> stop)
                if len(stem) >= 3 and stem[-1] == stem[-2] and (stem[:-1] + rep) in vocab:
                    return True
    return False


# ── Grapheme-to-Phoneme (G2P) Analyzer ───────────────────────────────────────

_G2P_DIGRAPHS: list[tuple[str, str, str]] = [
    ("tion", "ʃən", "SH AH0 N"),
    ("sion", "ʒən", "ZH AH0 N"),
    ("ough", "oʊ", "OW1"),
    ("eigh", "eɪ", "EY1"),
    ("sch", "ʃ", "SH"),
    ("tch", "tʃ", "CH"),
    ("igh", "aɪ", "AY1"),
    ("ph", "f", "F"),
    ("th", "θ", "TH"),
    ("sh", "ʃ", "SH"),
    ("ch", "tʃ", "CH"),
    ("zh", "ʒ", "ZH"),
    ("kh", "k", "K"),
    ("ng", "ŋ", "NG"),
    ("ck", "k", "K"),
    ("qu", "kw", "K W"),
    ("wh", "w", "W"),
    ("kn", "n", "N"),
    ("wr", "r", "R"),
    ("ae", "iː", "IY1"),
    ("oe", "oʊ", "OW1"),
    ("ee", "iː", "IY1"),
    ("ea", "iː", "IY1"),
    ("oo", "uː", "UW1"),
    ("ou", "aʊ", "AW1"),
    ("ow", "oʊ", "OW1"),
    ("ai", "eɪ", "EY1"),
    ("ay", "eɪ", "EY1"),
    ("oi", "ɔɪ", "OY1"),
    ("oy", "ɔɪ", "OY1"),
    ("au", "ɔː", "AO1"),
    ("aw", "ɔː", "AO1"),
    ("eu", "juː", "Y UW1"),
    ("ew", "juː", "Y UW1"),
    ("ie", "iː", "IY1"),
    ("ei", "eɪ", "EY1"),
]

_G2P_SINGLE: dict[str, tuple[str, str]] = {
    "a": ("æ", "AE"),
    "b": ("b", "B"),
    "c": ("k", "K"),
    "d": ("d", "D"),
    "e": ("ɛ", "EH"),
    "f": ("f", "F"),
    "g": ("ɡ", "G"),
    "h": ("h", "HH"),
    "i": ("ɪ", "IH"),
    "j": ("dʒ", "JH"),
    "k": ("k", "K"),
    "l": ("l", "L"),
    "m": ("m", "M"),
    "n": ("n", "N"),
    "o": ("ɒ", "AA"),
    "p": ("p", "P"),
    "q": ("k", "K"),
    "r": ("ɹ", "R"),
    "s": ("s", "S"),
    "t": ("t", "T"),
    "u": ("ʌ", "AH"),
    "v": ("v", "V"),
    "w": ("w", "W"),
    "x": ("ks", "K S"),
    "y": ("j", "Y"),
    "z": ("z", "Z"),
}

_VOWELS = set("aeiouy")


def split_syllables(word: str) -> list[str]:
    """Heuristic English syllable splitter for UI syllable pills."""
    clean = re.sub(r"[^A-Za-z'\-]", "", word)
    if not clean:
        return [word]
    if "-" in clean:
        parts: list[str] = []
        for seg in clean.split("-"):
            if seg:
                parts.extend(split_syllables(seg))
        return parts or [clean]
    if "'" in clean:
        parts = [p for p in clean.split("'") if p]
        if len(parts) > 1:
            return parts

    low = clean.lower()
    if len(low) <= 3:
        return [clean]

    syllables: list[str] = []
    start = 0
    i = 0
    while i < len(low):
        if low[i] in _VOWELS:
            while i < len(low) and low[i] in _VOWELS:
                i += 1
            cons_start = i
            while i < len(low) and low[i] not in _VOWELS:
                i += 1
            cons_len = i - cons_start
            if i < len(low):
                cut = cons_start + (cons_len // 2)
                if cut > start:
                    syllables.append(clean[start:cut])
                    start = cut
        else:
            i += 1

    if start < len(clean):
        if syllables and len(clean[start:]) == 1 and clean[start:].lower() == "e":
            syllables[-1] += clean[start:]
        else:
            syllables.append(clean[start:])

    return syllables or [clean]


def heuristic_g2p(word: str) -> tuple[str, str, list[str], list[int]]:
    """Produce approximate IPA, CMU ARPAbet, syllable list, and stress pattern."""
    syllables = split_syllables(word)
    stress_pattern = [1 if idx == 0 else (2 if idx == 2 else 0) for idx in range(len(syllables))]

    low = re.sub(r"[^a-z]", "", word.lower())
    if not low:
        return f"/{word}/", word.upper(), syllables, stress_pattern

    ipa_parts: list[str] = []
    cmu_parts: list[str] = []
    i = 0
    vowel_seen = 0
    while i < len(low):
        matched = False
        for grapheme, ipa_val, cmu_val in _G2P_DIGRAPHS:
            if low.startswith(grapheme, i):
                ipa_parts.append(ipa_val)
                cmu_parts.append(cmu_val)
                i += len(grapheme)
                matched = True
                break
        if matched:
            continue

        ch = low[i]
        # Silent trailing 'e'
        if ch == "e" and i == len(low) - 1 and len(low) > 2 and vowel_seen > 0:
            i += 1
            continue
        # Soft c/g before e, i, y
        if ch == "c" and i + 1 < len(low) and low[i + 1] in "eiy":
            ipa_parts.append("s")
            cmu_parts.append("S")
            i += 1
            continue
        if ch == "g" and i + 1 < len(low) and low[i + 1] in "eiy":
            ipa_parts.append("dʒ")
            cmu_parts.append("JH")
            i += 1
            continue

        ipa_ch, cmu_ch = _G2P_SINGLE.get(ch, (ch, ch.upper()))
        if ch in _VOWELS:
            stress = "1" if vowel_seen == 0 else "0"
            cmu_parts.append(f"{cmu_ch}{stress}")
            vowel_seen += 1
        else:
            cmu_parts.append(cmu_ch)
        ipa_parts.append(ipa_ch)
        i += 1

    ipa_str = "".join(ipa_parts)
    if len(syllables) > 1 and not ipa_str.startswith("ˈ"):
        ipa_str = f"ˈ{ipa_str}"
    return f"/{ipa_str}/", " ".join(cmu_parts), syllables, stress_pattern


def heuristic_respelling(phrase: str) -> str:
    """Create a clean, TTS-friendly phonetic respelling for an OOV/fantasy term."""
    low = phrase.lower().strip()
    if low in _KNOWN_FIXES_MAP:
        return _KNOWN_FIXES_MAP[low]

    # Multi-word or hyphenated terms: respell each part
    if " " in phrase:
        return " ".join(heuristic_respelling(p) for p in phrase.split())

    syllables = split_syllables(phrase)
    # Apply readable English phonetic substitutions on tricky clusters
    cleaned: list[str] = []
    for s in syllables:
        t = s
        t = re.sub(r"(?i)^ae", "Ay", t)
        t = re.sub(r"(?i)ae", "ay", t)
        t = re.sub(r"(?i)oe", "oh", t)
        t = re.sub(r"(?i)eu", "yoo", t)
        t = re.sub(r"(?i)kh", "k", t)
        t = re.sub(r"(?i)zh", "z", t)
        t = re.sub(r"(?i)^x", "Z", t)
        t = re.sub(r"'", "-", t)
        cleaned.append(t)
    joined = "-".join(c for c in cleaned if c)
    return joined if joined.lower() != phrase.lower() else phrase


def analyze_token(word: str) -> G2PTokenInfo:
    """Inspect a single token for IPA, CMU, OOV status, heteronyms, and TTS difficulty."""
    normalized = word.strip('.,!?;:"()[]{}').lower()
    ipa, cmu, syllables, stress = heuristic_g2p(word)

    reasons: list[str] = []
    score = 0.0

    known_fix = _KNOWN_FIXES_MAP.get(normalized)
    if known_fix:
        reasons.append("Known TTS mispronunciation")
        score += 0.75

    is_heteronym = normalized in ENGLISH_HETERONYMS
    heteronym_hints = ENGLISH_HETERONYMS.get(normalized, [])
    if is_heteronym:
        reasons.append("English heteronym (context-dependent)")
        score += 0.45

    is_oov = not _is_standard_english_word(word) and len(normalized) >= 3
    if is_oov:
        reasons.append("Not in standard English dictionary")
        score += 0.55

    if "'" in normalized and not normalized.endswith("'s") and not normalized.endswith("n't"):
        reasons.append("Internal apostrophe (fantasy/alien orthography)")
        score += 0.35

    if "-" in normalized and len(normalized) >= 5:
        reasons.append("Hyphenated proper noun or loanword")
        score += 0.25

    if _UNUSUAL_CLUSTER_RE.search(normalized):
        reasons.append("Unusual phonetic cluster")
        score += 0.3

    if word.isupper() and 2 <= len(word) <= 6 and word not in {"I", "A", "OK", "TV", "US", "UK"}:
        reasons.append("All-caps acronym")
        score += 0.35

    return G2PTokenInfo(
        word=word,
        normalized=normalized,
        ipa=ipa,
        cmu=cmu,
        syllables=syllables,
        stress_pattern=stress,
        is_oov=is_oov,
        is_heteronym=is_heteronym,
        heteronym_hints=heteronym_hints,
        difficulty_score=round(min(1.0, score), 2),
        difficulty_reasons=reasons,
        known_fix=known_fix,
    )


# ── Engine-Aware Rule Compilation & Live Audition ────────────────────────────


def compile_override_for_engine(
    sentence: str,
    phrase: str,
    replacement: str,
    override_type: str,
    engine_id: str,
    match_case: bool = False,
) -> str:
    """Compile a pronunciation override into the exact syntax best understood by the target engine."""
    if not phrase.strip() or not replacement.strip():
        return sentence

    flags = 0 if match_case else re.IGNORECASE
    pattern = re.compile(rf"\b{re.escape(phrase.strip())}\b", flags)

    eng = (engine_id or "").lower()
    compiled_token = replacement.strip()
    if override_type == "ipa":
        ipa_clean = compiled_token.strip("/")
        if "kokoro" in eng:
            compiled_token = f"[{phrase.strip()}](/{ipa_clean}/)"
        else:
            compiled_token = f"/{ipa_clean}/"
    elif override_type == "cmu":
        compiled_token = f"<{phrase.strip()}|{compiled_token}>"
    elif override_type == "ssml":
        compiled_token = (
            f'<phoneme alphabet="ipa" ph="{compiled_token.strip("/")}">{phrase.strip()}</phoneme>'
        )

    return pattern.sub(compiled_token, sentence)


def _readable_tts_text_for_local_audition(
    sentence: str,
    phrase: str,
    replacement: str,
    override_type: str,
    match_case: bool = False,
) -> str:
    """Convert any override mode into clean spoken text for local macOS `say` / WAV audition."""
    if not phrase.strip() or not replacement.strip():
        return sentence
    spoken_repl = replacement.strip()
    if override_type in ("ipa", "cmu", "ssml"):
        # For local `say` preview, strip markup and fall back to readable phonetic approximation
        spoken_repl = re.sub(r"[/<>ˈˌ]", "", spoken_repl)
        spoken_repl = spoken_repl.replace("ʃ", "sh").replace("tʃ", "ch").replace("θ", "th")
        spoken_repl = spoken_repl.replace("ŋ", "ng").replace("ə", "uh").replace("ɔː", "aw")
        spoken_repl = spoken_repl.replace("iː", "ee").replace("uː", "oo").replace("aɪ", "eye")
        spoken_repl = spoken_repl.replace("eɪ", "ay").replace("oʊ", "oh").replace("aʊ", "ow")
    flags = 0 if match_case else re.IGNORECASE
    return re.sub(rf"\b{re.escape(phrase.strip())}\b", spoken_repl, sentence, flags=flags)


def _cached_audition_wav(
    text: str,
    engine_id: str,
    speed: float,
    gender: str,
) -> tuple[bytes, int]:
    key = hashlib.sha256(f"{engine_id}|{gender}|{speed:.2f}|{text}".encode()).hexdigest()
    cached = _AUDITION_CACHE.get(key)
    if cached is not None:
        _AUDITION_CACHE.move_to_end(key)
        return cached

    # Slight speed differentiation per engine profile so multi-engine previews feel distinct
    engine_speed = speed
    if "kokoro" in engine_id:
        engine_speed = min(1.6, speed * 1.03)
    elif "chatterbox" in engine_id:
        engine_speed = max(0.6, speed * 0.97)

    wav_bytes, duration_ms = generate_segment_take_wav(
        text=text,
        gender=gender,
        delivery_type="dialogue",
        speed=engine_speed,
        sample_rate=24000,
    )
    _AUDITION_CACHE[key] = (wav_bytes, duration_ms)
    while len(_AUDITION_CACHE) > _AUDITION_CACHE_MAX:
        _AUDITION_CACHE.popitem(last=False)
    return wav_bytes, duration_ms


# ── LLM Structured Output Schemas ────────────────────────────────────────────


class _LLMSuggestOption(BaseModel):
    replacement: str = Field(..., min_length=1, max_length=255)
    ipa: str = Field(default="")
    cmu: str = Field(default="")
    style_label: str = Field(default="Natural")
    explanation: str = Field(default="")


class _LLMSuggestEnvelope(BaseModel):
    options: list[_LLMSuggestOption] = Field(default_factory=list)


class _LLMAuditItem(BaseModel):
    phrase: str = Field(..., min_length=2, max_length=255)
    needs_override: bool = Field(default=True)
    replacement: str = Field(default="", max_length=255)
    alternatives: list[str] = Field(default_factory=list)
    ipa: str = Field(default="")
    match_case: bool = Field(default=True)
    category: str = Field(default="Proper Noun")
    confidence: Literal["high", "needs_ear"] = Field(default="needs_ear")
    reason: str = Field(default="")


class _LLMAuditBatchEnvelope(BaseModel):
    items: list[_LLMAuditItem] = Field(default_factory=list)


_SUGGEST_SYSTEM_PROMPT = """You are an expert audiobook pronunciation director for English TTS engines (Qwen3-TTS, Chatterbox-Turbo, Kokoro-82M).
Given a tricky word/name and optional context sentence, return 3 practical pronunciation options:
1. "Natural Respelling" — intuitive English phonetic spelling using plain Latin letters and hyphens (e.g. "Deh-kyoo-lane", "Me-yol-neer").
2. "Crisp Syllable Break" — slightly clearer syllable separation for strict TTS engines.
3. "Alternate Reading" — a plausible second pronunciation if the name could be read another way.
Include approximate IPA and CMU ARPAbet for each option."""

_AUDIT_BATCH_SYSTEM_PROMPT = """You are an audiobook pronunciation director auditing candidate words extracted from a full novel.
For each candidate word (with its occurrence count, character flag, and 1 real example sentence):
1. Decide `needs_override`:
   - Set `needs_override = false` if an English TTS engine (Qwen3-TTS / Chatterbox / Kokoro) will already pronounce it naturally (e.g., standard English words, normal Western names, regular compound words, or simple typos).
   - Set `needs_override = true` ONLY if the TTS is likely to stumble or mispronounce it (fantasy/sci-fi names, Korean/Chinese/Japanese romanizations, magic spells, unusual loanwords, acronyms).
2. Provide `replacement`: an intuitive, plain-English phonetic respelling that ANY TTS engine reads cleanly (hyphens for syllable breaks, no obscure symbols).
3. Provide `alternatives`: 1-2 plausible alternative phonetic respellings (especially for ambiguous fantasy names).
4. Provide `ipa`: standard IPA inside slashes (e.g. "/dɛˈkjuːleɪn/").
5. Provide `category`: one of "Character", "Place", "Skill / Spell", "Loanword", "Acronym", "Proper Noun".
6. Provide `confidence`:
   - "high" when there is one clear canonical pronunciation (e.g., Mjolnir -> Me-yol-neer, Orichalcum -> Orikalkum, Baek Yu-Seol -> Beck Yoo-Suhl).
   - "needs_ear" when the author/user might prefer one of two valid readings (e.g., Kael -> Kale vs Kah-el).
7. Provide a short, friendly 1-sentence `reason`."""


# ── Main Lab Service (G2P, Suggest, Audition) ────────────────────────────────


class PronunciationLabService:
    @staticmethod
    def inspect_text(text: str, target_engine: str = "qwen3-tts") -> G2PInspectResponse:
        raw_tokens = re.findall(r"[A-Za-z][A-Za-z'\-]*[A-Za-z]|[A-Za-z]", text)
        tokens: list[G2PTokenInfo] = []
        seen_flagged = 0
        for tok in raw_tokens:
            info = analyze_token(tok)
            if info.difficulty_score >= 0.45:
                seen_flagged += 1
            tokens.append(info)

        return G2PInspectResponse(
            text=text,
            target_engine=target_engine,
            backend_engine="novelova-g2p-v1",
            tokens=tokens,
            flagged_count=seen_flagged,
        )

    @staticmethod
    async def suggest_pronunciations(
        dto: PronunciationSuggestRequest,
    ) -> PronunciationSuggestResponse:
        phrase = dto.phrase.strip()
        try:
            env, _usage = await StructuredLLMClient.complete_json(
                system_prompt=_SUGGEST_SYSTEM_PROMPT,
                user_payload={
                    "phrase": phrase,
                    "context_sentence": dto.context_sentence or "",
                    "target_engine": dto.target_engine,
                    "user_hint": dto.hint or "",
                },
                response_model=_LLMSuggestEnvelope,
                temperature=0.2,
            )
            if env.options:
                return PronunciationSuggestResponse(
                    phrase=phrase,
                    options=[
                        PronunciationCandidateOption(
                            replacement=opt.replacement.strip(),
                            ipa=opt.ipa.strip(),
                            cmu=opt.cmu.strip(),
                            style_label=opt.style_label.strip() or "Natural",
                            explanation=opt.explanation.strip(),
                        )
                        for opt in env.options[:4]
                        if opt.replacement.strip()
                    ],
                    source="llm",
                )
        except Exception as exc:
            logger.info(
                "LLM suggest unavailable for '%s', falling back to heuristic: %s", phrase, exc
            )

        # Deterministic heuristic fallback
        ipa, cmu, syllables, _ = heuristic_g2p(phrase)
        primary = heuristic_respelling(phrase)
        spaced = " ".join(syllables)
        hyphenated = "-".join(syllables)
        options: list[PronunciationCandidateOption] = [
            PronunciationCandidateOption(
                replacement=primary,
                ipa=ipa,
                cmu=cmu,
                style_label="Natural Respelling",
                explanation="Phonetic English respelling safe across all TTS engines.",
            )
        ]
        if spaced.lower() != primary.lower():
            options.append(
                PronunciationCandidateOption(
                    replacement=spaced,
                    ipa=ipa,
                    cmu=cmu,
                    style_label="Spaced Syllables",
                    explanation="Gentle pause between syllables for clearer articulation.",
                )
            )
        if hyphenated.lower() not in {primary.lower(), spaced.lower()}:
            options.append(
                PronunciationCandidateOption(
                    replacement=hyphenated,
                    ipa=ipa,
                    cmu=cmu,
                    style_label="Hyphenated",
                    explanation="Compact syllable guidance for fast-paced dialogue.",
                )
            )

        return PronunciationSuggestResponse(
            phrase=phrase,
            options=options,
            source="heuristic",
        )

    @staticmethod
    def audition(dto: PronunciationAuditionRequest) -> PronunciationAuditionResponse:
        engines = [e.strip() for e in (dto.engine_ids or ["qwen3-tts"]) if e.strip()][:3]
        if not engines:
            engines = ["qwen3-tts"]

        clips: list[EngineAuditionClip] = []
        for engine_id in engines:
            spec = TTS_MODELS_CATALOG.get(engine_id)
            engine_name = spec.name if spec else engine_id

            compiled_before = dto.sentence.strip()
            compiled_after = compile_override_for_engine(
                sentence=compiled_before,
                phrase=dto.phrase,
                replacement=dto.replacement,
                override_type=dto.override_type,
                engine_id=engine_id,
                match_case=dto.match_case,
            )
            spoken_after = _readable_tts_text_for_local_audition(
                sentence=compiled_before,
                phrase=dto.phrase,
                replacement=dto.replacement,
                override_type=dto.override_type,
                match_case=dto.match_case,
            )

            before_wav, before_ms = _cached_audition_wav(
                text=compiled_before,
                engine_id=engine_id,
                speed=dto.speed,
                gender=dto.gender,
            )
            after_wav, after_ms = _cached_audition_wav(
                text=spoken_after,
                engine_id=engine_id,
                speed=dto.speed,
                gender=dto.gender,
            )

            clips.append(
                EngineAuditionClip(
                    engine_id=engine_id,
                    engine_name=engine_name,
                    compiled_before=compiled_before,
                    compiled_after=compiled_after,
                    before_audio_base64=base64.b64encode(before_wav).decode("ascii"),
                    after_audio_base64=base64.b64encode(after_wav).decode("ascii"),
                    before_duration_ms=before_ms,
                    after_duration_ms=after_ms,
                    sample_rate=24000,
                    runtime_mode="local-preview",
                )
            )

        return PronunciationAuditionResponse(
            sentence=dto.sentence,
            phrase=dto.phrase,
            replacement=dto.replacement,
            clips=clips,
        )


# ── Reusable Glossary Service ────────────────────────────────────────────────


class GlossaryService:
    @staticmethod
    def _to_response(
        g: PronunciationGlossaryModel, include_entries: bool = True
    ) -> GlossaryResponse:
        entries = sorted(g.entries or [], key=lambda e: e.phrase.lower())
        return GlossaryResponse(
            id=g.id,
            user_id=g.user_id,
            name=g.name,
            description=g.description,
            genre_tag=g.genre_tag,
            entries_count=len(entries),
            attached_project_ids=[link.project_id for link in (g.project_links or [])],
            entries=[GlossaryEntryResponse.model_validate(e) for e in entries]
            if include_entries
            else [],
            created_at=g.created_at,
            updated_at=g.updated_at,
        )

    @classmethod
    async def list_glossaries(cls, user_id: str, db: AsyncSession) -> list[GlossaryResponse]:
        rows = list(
            (
                await db.execute(
                    select(PronunciationGlossaryModel)
                    .where(PronunciationGlossaryModel.user_id == user_id)
                    .order_by(PronunciationGlossaryModel.updated_at.desc())
                )
            )
            .scalars()
            .all()
        )
        return [cls._to_response(g, include_entries=True) for g in rows]

    @classmethod
    async def create_glossary(
        cls, user_id: str, dto: GlossaryCreateSchema, db: AsyncSession
    ) -> GlossaryResponse:
        glossary = PronunciationGlossaryModel(
            id=str(uuid.uuid4()),
            user_id=user_id,
            name=dto.name.strip(),
            description=dto.description.strip() if dto.description else None,
            genre_tag=dto.genre_tag.strip() if dto.genre_tag else None,
        )
        db.add(glossary)
        await db.flush()

        if dto.seed_starter_pack:
            for phrase, repl in FICTION_STARTER_PACK:
                ipa, cmu, _, _ = heuristic_g2p(repl)
                db.add(
                    GlossaryEntryModel(
                        id=str(uuid.uuid4()),
                        glossary_id=glossary.id,
                        phrase=phrase,
                        override_type="respelling",
                        replacement=repl,
                        ipa_value=ipa,
                        cmu_value=cmu,
                        match_case=False,
                        category="Fiction Starter",
                    )
                )

        await db.commit()
        await db.refresh(glossary)
        return cls._to_response(glossary, include_entries=True)

    @classmethod
    async def get_glossary(
        cls, glossary_id: str, user_id: str, db: AsyncSession
    ) -> GlossaryResponse:
        glossary = await cls._get_owned(glossary_id, user_id, db)
        return cls._to_response(glossary, include_entries=True)

    @classmethod
    async def update_glossary(
        cls, glossary_id: str, user_id: str, dto: GlossaryUpdateSchema, db: AsyncSession
    ) -> GlossaryResponse:
        glossary = await cls._get_owned(glossary_id, user_id, db)
        if dto.name is not None:
            glossary.name = dto.name.strip()
        if dto.description is not None:
            glossary.description = dto.description.strip() or None
        if dto.genre_tag is not None:
            glossary.genre_tag = dto.genre_tag.strip() or None
        await db.commit()
        await db.refresh(glossary)
        return cls._to_response(glossary, include_entries=True)

    @classmethod
    async def delete_glossary(cls, glossary_id: str, user_id: str, db: AsyncSession) -> None:
        glossary = await cls._get_owned(glossary_id, user_id, db)
        await db.delete(glossary)
        await db.commit()

    @classmethod
    async def add_entry(
        cls, glossary_id: str, user_id: str, dto: GlossaryEntryCreateSchema, db: AsyncSession
    ) -> GlossaryEntryResponse:
        glossary = await cls._get_owned(glossary_id, user_id, db)
        ipa = dto.ipa_value
        cmu = dto.cmu_value
        if not ipa or not cmu:
            h_ipa, h_cmu, _, _ = heuristic_g2p(dto.replacement)
            ipa = ipa or h_ipa
            cmu = cmu or h_cmu

        entry = GlossaryEntryModel(
            id=str(uuid.uuid4()),
            glossary_id=glossary.id,
            phrase=dto.phrase.strip(),
            override_type=dto.override_type,
            replacement=dto.replacement.strip(),
            ipa_value=ipa,
            cmu_value=cmu,
            match_case=dto.match_case,
            category=dto.category,
            sample_sentence=dto.sample_sentence,
            notes=dto.notes,
            verified_models=dto.verified_models or [],
        )
        db.add(entry)
        await db.commit()
        await db.refresh(entry)
        return GlossaryEntryResponse.model_validate(entry)

    @classmethod
    async def update_entry(
        cls,
        glossary_id: str,
        entry_id: str,
        user_id: str,
        dto: GlossaryEntryUpdateSchema,
        db: AsyncSession,
    ) -> GlossaryEntryResponse:
        await cls._get_owned(glossary_id, user_id, db)
        entry = await db.get(GlossaryEntryModel, entry_id)
        if not entry or entry.glossary_id != glossary_id:
            raise NotFoundError(f"Glossary entry '{entry_id}' not found")
        for field_name in (
            "phrase",
            "override_type",
            "replacement",
            "ipa_value",
            "cmu_value",
            "match_case",
            "category",
            "sample_sentence",
            "notes",
            "verified_models",
        ):
            val = getattr(dto, field_name)
            if val is not None:
                setattr(entry, field_name, val.strip() if isinstance(val, str) else val)
        await db.commit()
        await db.refresh(entry)
        return GlossaryEntryResponse.model_validate(entry)

    @classmethod
    async def delete_entry(
        cls, glossary_id: str, entry_id: str, user_id: str, db: AsyncSession
    ) -> None:
        await cls._get_owned(glossary_id, user_id, db)
        entry = await db.get(GlossaryEntryModel, entry_id)
        if not entry or entry.glossary_id != glossary_id:
            raise NotFoundError(f"Glossary entry '{entry_id}' not found")
        await db.delete(entry)
        await db.commit()

    @classmethod
    async def import_entries(
        cls, glossary_id: str, user_id: str, dto: GlossaryImportRequest, db: AsyncSession
    ) -> GlossaryResponse:
        glossary = await cls._get_owned(glossary_id, user_id, db)
        existing_lower = {e.phrase.strip().lower() for e in (glossary.entries or [])}
        for item in dto.entries:
            phrase = item.phrase.strip()
            if not phrase or phrase.lower() in existing_lower:
                continue
            h_ipa, h_cmu, _, _ = heuristic_g2p(item.replacement)
            db.add(
                GlossaryEntryModel(
                    id=str(uuid.uuid4()),
                    glossary_id=glossary.id,
                    phrase=phrase,
                    override_type=item.override_type,
                    replacement=item.replacement.strip(),
                    ipa_value=item.ipa_value or h_ipa,
                    cmu_value=item.cmu_value or h_cmu,
                    match_case=item.match_case,
                    category=item.category,
                    sample_sentence=item.sample_sentence,
                    notes=item.notes,
                    verified_models=item.verified_models or [],
                )
            )
            existing_lower.add(phrase.lower())
        await db.commit()
        await db.refresh(glossary)
        return cls._to_response(glossary, include_entries=True)

    @classmethod
    async def export_pls_xml(cls, glossary_id: str, user_id: str, db: AsyncSession) -> str:
        """Export glossary as a standard W3C Pronunciation Lexicon Specification (.pls) XML document."""
        glossary = await cls._get_owned(glossary_id, user_id, db)
        lexicon = ET.Element(
            "lexicon",
            {
                "version": "1.0",
                "xmlns": "http://www.w3.org/2005/01/pronunciation-lexicon",
                "alphabet": "ipa",
                "xml:lang": "en-US",
            },
        )
        for entry in sorted(glossary.entries or [], key=lambda e: e.phrase.lower()):
            lexeme = ET.SubElement(lexicon, "lexeme")
            grapheme = ET.SubElement(lexeme, "grapheme")
            grapheme.text = entry.phrase
            if entry.ipa_value:
                phoneme = ET.SubElement(lexeme, "phoneme")
                phoneme.text = entry.ipa_value.strip("/")
            alias = ET.SubElement(lexeme, "alias")
            alias.text = entry.replacement
        ET.indent(lexicon, space="  ")
        return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(lexicon, encoding="unicode")

    @classmethod
    async def attach_to_project(
        cls, glossary_id: str, user_id: str, dto: GlossaryAttachRequest, db: AsyncSession
    ) -> dict[str, Any]:
        glossary = await cls._get_owned(glossary_id, user_id, db)
        project = await db.get(ProjectModel, dto.project_id)
        if not project:
            raise NotFoundError(f"Project '{dto.project_id}' not found")

        existing_link = (
            await db.execute(
                select(ProjectGlossaryLinkModel).where(
                    ProjectGlossaryLinkModel.project_id == dto.project_id,
                    ProjectGlossaryLinkModel.glossary_id == glossary_id,
                )
            )
        ).scalar_one_or_none()
        if not existing_link:
            db.add(
                ProjectGlossaryLinkModel(
                    id=str(uuid.uuid4()),
                    project_id=dto.project_id,
                    glossary_id=glossary_id,
                )
            )

        synced_count = 0
        if dto.sync_to_project_rules:
            existing_rules = list(
                (
                    await db.execute(
                        select(PronunciationRuleModel).where(
                            PronunciationRuleModel.project_id == dto.project_id
                        )
                    )
                )
                .scalars()
                .all()
            )
            existing_map = {r.phrase.strip().lower(): r for r in existing_rules}
            for entry in glossary.entries or []:
                key = entry.phrase.strip().lower()
                if key in existing_map:
                    rule = existing_map[key]
                    rule.replacement = entry.replacement
                    rule.match_case = entry.match_case
                    rule.is_active = True
                else:
                    db.add(
                        PronunciationRuleModel(
                            id=str(uuid.uuid4()),
                            project_id=dto.project_id,
                            phrase=entry.phrase,
                            replacement=entry.replacement,
                            match_case=entry.match_case,
                            scope="entire_manuscript",
                            occurrences_count=0,
                            excluded_segment_ids=[],
                            is_active=True,
                        )
                    )
                synced_count += 1

        await db.commit()
        return {
            "glossary_id": glossary_id,
            "project_id": dto.project_id,
            "synced_rules_count": synced_count,
        }

    @staticmethod
    async def _get_owned(
        glossary_id: str, user_id: str, db: AsyncSession
    ) -> PronunciationGlossaryModel:
        glossary = await db.get(PronunciationGlossaryModel, glossary_id)
        if not glossary or glossary.user_id != user_id:
            raise NotFoundError(f"Glossary '{glossary_id}' not found")
        return glossary


# ── Full-Novel Pronunciation Audit Service ───────────────────────────────────

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")
_WORD_TOKEN_RE = re.compile(r"\b[A-Za-z][A-Za-z'\-]{1,36}[A-Za-z]\b|\b[A-Z]{2,5}\b")
_MULTIWORD_PROPER_RE = re.compile(r"\b([A-Z][a-z'\-]{1,20}(?:[\s\-][A-Z][a-z'\-]{1,20}){1,2})\b")


def _extract_example_sentence(text: str, phrase: str) -> str:
    """Grab a clean, readable single sentence containing `phrase`."""
    for sent in _SENTENCE_SPLIT_RE.split(text.strip()):
        if re.search(rf"\b{re.escape(phrase)}\b", sent, flags=re.IGNORECASE):
            s = sent.strip()
            return s if len(s) <= 220 else s[:217] + "..."
    return text.strip()[:220]


class PronunciationAuditService:
    @staticmethod
    def _to_response(job: PronunciationAuditJobModel, project_title: str = "") -> AuditJobResponse:
        items = [AuditCandidateItem(**item) for item in (job.items_json or [])]
        high_pending = sum(1 for i in items if i.status == "pending" and i.confidence == "high")
        ear_pending = sum(1 for i in items if i.status == "pending" and i.confidence == "needs_ear")
        return AuditJobResponse(
            id=job.id,
            project_id=job.project_id,
            project_title=project_title,
            status=job.status,
            total_chapters=job.total_chapters,
            total_segments=job.total_segments,
            total_unique_tokens=job.total_unique_tokens,
            raw_candidates_count=job.raw_candidates_count,
            flagged_count=job.flagged_count,
            approved_count=job.approved_count,
            skipped_count=job.skipped_count,
            high_confidence_pending_count=high_pending,
            needs_ear_pending_count=ear_pending,
            progress_percent=job.progress_percent,
            current_step=job.current_step,
            error_message=job.error_message,
            items=items,
            usage=job.usage_json or {},
            created_at=job.created_at,
            updated_at=job.updated_at,
            completed_at=job.completed_at,
        )

    @classmethod
    async def start_audit(
        cls,
        user_id: str,
        dto: NovelAuditStartRequest,
        db: AsyncSession,
        *,
        run_inline: bool = False,
    ) -> AuditJobResponse:
        project = await db.get(ProjectModel, dto.project_id)
        if not project:
            raise NotFoundError(f"Project '{dto.project_id}' not found")

        job = PronunciationAuditJobModel(
            id=str(uuid.uuid4()),
            project_id=project.id,
            user_id=user_id,
            status="running",
            progress_percent=5.0,
            current_step="Scanning all chapters for tricky words...",
            started_at=datetime.now(UTC),
        )
        db.add(job)
        await db.commit()
        await db.refresh(job)

        if run_inline:
            await cls._execute_audit(
                job_id=job.id,
                max_candidates=dto.max_candidates,
                use_llm=dto.use_llm,
                include_starter_matches=dto.include_starter_matches,
                db=db,
            )
            await db.refresh(job)
        else:
            asyncio.create_task(
                cls._execute_audit_background(
                    job_id=job.id,
                    max_candidates=dto.max_candidates,
                    use_llm=dto.use_llm,
                    include_starter_matches=dto.include_starter_matches,
                )
            )

        return cls._to_response(job, project_title=project.title)

    @classmethod
    async def _execute_audit_background(
        cls,
        job_id: str,
        max_candidates: int,
        use_llm: bool,
        include_starter_matches: bool,
    ) -> None:
        factory = get_session_factory()
        async with factory() as session:
            try:
                await cls._execute_audit(
                    job_id=job_id,
                    max_candidates=max_candidates,
                    use_llm=use_llm,
                    include_starter_matches=include_starter_matches,
                    db=session,
                )
            except Exception as exc:
                logger.exception(
                    "Background pronunciation audit failed for job %s: %s", job_id, exc
                )
                job = await session.get(PronunciationAuditJobModel, job_id)
                if job:
                    job.status = "failed"
                    job.error_message = str(exc)
                    job.current_step = "Audit failed"
                    await session.commit()

    @classmethod
    async def _execute_audit(
        cls,
        *,
        job_id: str,
        max_candidates: int,
        use_llm: bool,
        include_starter_matches: bool,
        db: AsyncSession,
    ) -> None:
        job = await db.get(PronunciationAuditJobModel, job_id)
        if not job:
            return

        project_id = job.project_id
        project = await db.get(ProjectModel, project_id)

        # 1. Load existing rules so we don't re-ask about already-configured terms
        existing_rules = list(
            (
                await db.execute(
                    select(PronunciationRuleModel).where(
                        PronunciationRuleModel.project_id == project_id
                    )
                )
            )
            .scalars()
            .all()
        )
        existing_lower = {r.phrase.strip().lower() for r in existing_rules}

        # 2. Load known character names & aliases
        chars = list(
            (
                await db.execute(
                    select(CharacterModel).where(
                        CharacterModel.project_id == project_id,
                        CharacterModel.is_system.is_(False),
                        CharacterModel.is_general.is_(False),
                    )
                )
            )
            .scalars()
            .all()
        )
        character_names: dict[str, str] = {}
        for c in chars:
            if c.name and len(c.name.strip()) >= 2:
                character_names[c.name.strip().lower()] = c.name.strip()
            for alias in c.aliases or []:
                if alias and len(alias.strip()) >= 2:
                    character_names[alias.strip().lower()] = alias.strip()

        # 3. Load ALL chapters & segments of the novel
        chapters = list(
            (
                await db.execute(
                    select(ChapterModel)
                    .where(ChapterModel.project_id == project_id)
                    .order_by(ChapterModel.order_index.asc())
                )
            )
            .scalars()
            .all()
        )
        segments = [
            row[0]
            for row in (
                await db.execute(
                    select(ScriptSegmentModel.text)
                    .join(ChapterModel, ScriptSegmentModel.chapter_id == ChapterModel.id)
                    .where(ChapterModel.project_id == project_id)
                )
            ).all()
            if row[0]
        ]

        job.total_chapters = len(chapters)
        job.total_segments = len(segments)
        job.progress_percent = 25.0
        job.current_step = f"Analyzing {len(chapters)} chapters ({len(segments)} segments)..."
        await db.commit()

        # ── Layer 1: Deterministic Full-Novel Candidate Miner ────────────────
        unique_tokens: set[str] = set()
        candidates: dict[str, dict[str, Any]] = {}

        def _record_candidate(
            phrase: str,
            segment_text: str,
            reason: str,
            base_score: float,
            is_char: bool = False,
            known_fix: str | None = None,
        ) -> None:
            key = phrase.strip().lower()
            if not key or key in existing_lower:
                return
            entry = candidates.get(key)
            if entry is None:
                candidates[key] = {
                    "phrase": phrase.strip(),
                    "occurrences": 1,
                    "score": base_score,
                    "reasons": {reason},
                    "is_character": is_char,
                    "known_fix": known_fix,
                    "example_sentence": _extract_example_sentence(segment_text, phrase.strip()),
                }
            else:
                entry["occurrences"] += 1
                entry["score"] = max(entry["score"], base_score)
                entry["reasons"].add(reason)
                if is_char:
                    entry["is_character"] = True
                if known_fix and not entry["known_fix"]:
                    entry["known_fix"] = known_fix
                # Prefer capitalized display form if seen capitalized
                if phrase[0].isupper() and not entry["phrase"][0].isupper():
                    entry["phrase"] = phrase.strip()

        for seg_text in segments:
            # Scan single tokens
            for m in _WORD_TOKEN_RE.finditer(seg_text):
                tok = m.group(0)
                low = tok.lower()
                unique_tokens.add(low)

                if low in existing_lower:
                    continue

                is_char = low in character_names
                known_fix = _KNOWN_FIXES_MAP.get(low) if include_starter_matches else None

                if known_fix:
                    _record_candidate(
                        tok,
                        seg_text,
                        "Known TTS pitfall word",
                        0.95,
                        is_char=is_char,
                        known_fix=known_fix,
                    )
                    continue

                is_oov = not _is_standard_english_word(tok)
                if is_oov:
                    score = 0.65
                    reason = "Out-of-vocabulary word"
                    if "'" in tok and not low.endswith("'s"):
                        score += 0.2
                        reason = "Fantasy / apostrophe orthography"
                    elif "-" in tok:
                        score += 0.2
                        reason = "Hyphenated name or loanword"
                    elif _UNUSUAL_CLUSTER_RE.search(low):
                        score += 0.2
                        reason = "Unusual phonetic cluster"
                    elif tok.isupper() and 2 <= len(tok) <= 5:
                        score += 0.15
                        reason = "All-caps acronym"
                    if is_char:
                        score += 0.25
                        reason = "Character name (OOV)"
                    _record_candidate(tok, seg_text, reason, score, is_char=is_char)

            # Scan multi-word proper names (e.g. "Baek Yu-Seol")
            for m in _MULTIWORD_PROPER_RE.finditer(seg_text):
                phrase = m.group(1).strip()
                low = phrase.lower()
                if low in existing_lower:
                    continue
                parts = re.split(r"[\s\-]+", phrase)
                if any(not _is_standard_english_word(p) for p in parts) or low in character_names:
                    _record_candidate(
                        phrase,
                        seg_text,
                        "Multi-word proper name",
                        0.85 if low in character_names else 0.72,
                        is_char=low in character_names,
                    )

        # Also ensure cast character names with OOV parts appear even if rarely mentioned
        for low_name, disp_name in character_names.items():
            if low_name in existing_lower or low_name in candidates:
                continue
            parts = re.split(r"[\s\-]+", disp_name)
            if any(not _is_standard_english_word(p) for p in parts):
                candidates[low_name] = {
                    "phrase": disp_name,
                    "occurrences": 1,
                    "score": 0.9,
                    "reasons": {"Cast character name"},
                    "is_character": True,
                    "known_fix": _KNOWN_FIXES_MAP.get(low_name),
                    "example_sentence": f"{disp_name} stepped forward into the hall.",
                }

        # Rank by impact: occurrences weight + difficulty score + character boost
        ranked = sorted(
            candidates.values(),
            key=lambda c: (
                -(
                    c["score"]
                    + (0.4 if c["is_character"] else 0.0)
                    + min(1.5, c["occurrences"] * 0.05)
                ),
                -c["occurrences"],
                c["phrase"].lower(),
            ),
        )[:max_candidates]

        job.total_unique_tokens = len(unique_tokens)
        job.raw_candidates_count = len(candidates)
        job.progress_percent = 50.0
        job.current_step = f"Found {len(ranked)} tricky terms — refining pronunciation fixes..."
        await db.commit()

        # ── Layer 2: Batched LLM Pronunciation Director ──────────────────────
        audit_items: list[dict[str, Any]] = []
        total_usage: dict[str, int] = {
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
        }
        llm_succeeded = False

        if use_llm and ranked:
            batch_size = 35
            batches = [ranked[i : i + batch_size] for i in range(0, len(ranked), batch_size)]
            for b_idx, batch in enumerate(batches):
                try:
                    job.progress_percent = round(50.0 + (45.0 * (b_idx / max(1, len(batches)))), 1)
                    job.current_step = (
                        f"AI Director reviewing batch {b_idx + 1} of {len(batches)}..."
                    )
                    await db.commit()

                    payload_items = [
                        {
                            "phrase": c["phrase"],
                            "occurrences": c["occurrences"],
                            "is_character_name": c["is_character"],
                            "signals": sorted(c["reasons"]),
                            "known_hint": c["known_fix"] or "",
                            "example_sentence": c["example_sentence"],
                        }
                        for c in batch
                    ]
                    batch_env, usage = await StructuredLLMClient.complete_json(
                        system_prompt=_AUDIT_BATCH_SYSTEM_PROMPT,
                        user_payload={
                            "project_title": project.title if project else "",
                            "candidates": payload_items,
                        },
                        response_model=_LLMAuditBatchEnvelope,
                        temperature=0.1,
                    )
                    llm_succeeded = True
                    for k in total_usage:
                        total_usage[k] += int(usage.get(k, 0) or 0)

                    by_phrase = {c["phrase"].lower(): c for c in batch}
                    for item in batch_env.items:
                        if not item.needs_override or not item.replacement.strip():
                            continue
                        src = by_phrase.get(item.phrase.strip().lower())
                        if not src:
                            continue
                        ipa_val = item.ipa.strip() or heuristic_g2p(item.replacement)[0]
                        cmu_val = heuristic_g2p(item.replacement)[1]
                        alts = [
                            a.strip()
                            for a in item.alternatives
                            if a.strip() and a.strip().lower() != item.replacement.strip().lower()
                        ][:3]
                        audit_items.append(
                            AuditCandidateItem(
                                item_id=str(uuid.uuid4()),
                                phrase=src["phrase"],
                                replacement=item.replacement.strip(),
                                alternatives=alts,
                                ipa=ipa_val,
                                cmu=cmu_val,
                                match_case=item.match_case,
                                category=item.category.strip()
                                or ("Character" if src["is_character"] else "Proper Noun"),
                                confidence=item.confidence,
                                reason=item.reason.strip() or ", ".join(sorted(src["reasons"])),
                                occurrences_count=src["occurrences"],
                                is_character_name=src["is_character"],
                                example_sentence=src["example_sentence"],
                                status="pending",
                            ).model_dump()
                        )
                except Exception as exc:
                    logger.info(
                        "LLM audit batch %d fallback to deterministic heuristics: %s",
                        b_idx + 1,
                        exc,
                    )
                    break

        # Deterministic fallback when LLM is disabled or unavailable
        if not llm_succeeded:
            for c in ranked:
                phrase = c["phrase"]
                repl = c["known_fix"] or heuristic_respelling(phrase)
                ipa, cmu, syllables, _ = heuristic_g2p(repl)
                alts: list[str] = []
                spaced = " ".join(syllables)
                if spaced.lower() != repl.lower():
                    alts.append(spaced)
                confidence: Literal["high", "needs_ear"] = "high" if c["known_fix"] else "needs_ear"
                category = (
                    "Character"
                    if c["is_character"]
                    else ("Acronym" if phrase.isupper() else "Proper Noun")
                )
                audit_items.append(
                    AuditCandidateItem(
                        item_id=str(uuid.uuid4()),
                        phrase=phrase,
                        replacement=repl,
                        alternatives=alts,
                        ipa=ipa,
                        cmu=cmu,
                        match_case=phrase[0].isupper(),
                        category=category,
                        confidence=confidence,
                        reason="; ".join(sorted(c["reasons"])),
                        occurrences_count=c["occurrences"],
                        is_character_name=c["is_character"],
                        example_sentence=c["example_sentence"],
                        status="pending",
                    ).model_dump()
                )

        job.items_json = audit_items
        job.flagged_count = len(audit_items)
        job.approved_count = 0
        job.skipped_count = 0
        job.usage_json = total_usage
        job.status = "ready"
        job.progress_percent = 100.0
        job.current_step = f"Ready for review ({len(audit_items)} words flagged)"
        job.completed_at = datetime.now(UTC)
        await db.commit()

    @classmethod
    async def list_audits(
        cls, user_id: str, project_id: str | None, db: AsyncSession
    ) -> list[AuditJobResponse]:
        stmt = (
            select(PronunciationAuditJobModel)
            .where(PronunciationAuditJobModel.user_id == user_id)
            .order_by(PronunciationAuditJobModel.created_at.desc())
            .limit(20)
        )
        if project_id:
            stmt = stmt.where(PronunciationAuditJobModel.project_id == project_id)
        jobs = list((await db.execute(stmt)).scalars().all())
        project_ids = {j.project_id for j in jobs}
        titles: dict[str, str] = {}
        if project_ids:
            rows = (
                await db.execute(
                    select(ProjectModel.id, ProjectModel.title).where(
                        ProjectModel.id.in_(project_ids)
                    )
                )
            ).all()
            titles = {r[0]: r[1] for r in rows}
        return [cls._to_response(j, project_title=titles.get(j.project_id, "")) for j in jobs]

    @classmethod
    async def get_audit(cls, audit_id: str, user_id: str, db: AsyncSession) -> AuditJobResponse:
        job = await cls._get_owned(audit_id, user_id, db)
        project = await db.get(ProjectModel, job.project_id)
        return cls._to_response(job, project_title=project.title if project else "")

    @classmethod
    async def update_item_decision(
        cls,
        audit_id: str,
        item_id: str,
        user_id: str,
        dto: AuditItemDecisionRequest,
        db: AsyncSession,
    ) -> AuditJobResponse:
        job = await cls._get_owned(audit_id, user_id, db)
        items = [dict(i) for i in (job.items_json or [])]
        found = False
        for item in items:
            if item.get("item_id") == item_id:
                item["status"] = dto.status
                if dto.replacement is not None:
                    item["replacement"] = dto.replacement.strip()
                if dto.ipa is not None:
                    item["ipa"] = dto.ipa.strip()
                if dto.match_case is not None:
                    item["match_case"] = dto.match_case
                found = True
                break
        if not found:
            raise NotFoundError(f"Audit item '{item_id}' not found")

        job.items_json = items
        job.approved_count = sum(1 for i in items if i.get("status") == "approved")
        job.skipped_count = sum(1 for i in items if i.get("status") == "skipped")
        await db.commit()
        await db.refresh(job)
        project = await db.get(ProjectModel, job.project_id)
        return cls._to_response(job, project_title=project.title if project else "")

    @classmethod
    async def bulk_approve(
        cls,
        audit_id: str,
        user_id: str,
        dto: AuditBulkApproveRequest,
        db: AsyncSession,
    ) -> AuditJobResponse:
        job = await cls._get_owned(audit_id, user_id, db)
        items = [dict(i) for i in (job.items_json or [])]
        for item in items:
            if item.get("status") != "pending":
                continue
            if dto.confidence == "all" or item.get("confidence") == "high":
                item["status"] = "approved"
        job.items_json = items
        job.approved_count = sum(1 for i in items if i.get("status") == "approved")
        job.skipped_count = sum(1 for i in items if i.get("status") == "skipped")
        await db.commit()
        await db.refresh(job)
        project = await db.get(ProjectModel, job.project_id)
        return cls._to_response(job, project_title=project.title if project else "")

    @classmethod
    async def apply_audit(
        cls,
        audit_id: str,
        user_id: str,
        dto: AuditApplyRequest,
        db: AsyncSession,
    ) -> AuditApplyResponse:
        job = await cls._get_owned(audit_id, user_id, db)
        approved = [i for i in (job.items_json or []) if i.get("status") == "approved"]

        rules_created = 0
        rules_updated = 0
        total_occ = sum(int(i.get("occurrences_count", 0) or 0) for i in approved)

        if dto.apply_to_project and approved:
            existing_rules = list(
                (
                    await db.execute(
                        select(PronunciationRuleModel).where(
                            PronunciationRuleModel.project_id == job.project_id
                        )
                    )
                )
                .scalars()
                .all()
            )
            existing_map = {r.phrase.strip().lower(): r for r in existing_rules}
            for item in approved:
                phrase = str(item["phrase"]).strip()
                repl = str(item["replacement"]).strip()
                match_case = bool(item.get("match_case", True))
                occ = int(item.get("occurrences_count", 0) or 0)
                key = phrase.lower()
                if key in existing_map:
                    rule = existing_map[key]
                    rule.replacement = repl
                    rule.match_case = match_case
                    rule.occurrences_count = max(rule.occurrences_count, occ)
                    rule.is_active = True
                    rules_updated += 1
                else:
                    db.add(
                        PronunciationRuleModel(
                            id=str(uuid.uuid4()),
                            project_id=job.project_id,
                            phrase=phrase,
                            replacement=repl,
                            match_case=match_case,
                            scope="entire_manuscript",
                            occurrences_count=occ,
                            excluded_segment_ids=[],
                            is_active=True,
                        )
                    )
                    rules_created += 1

        # Optional reusable glossary save
        glossary: PronunciationGlossaryModel | None = None
        glossary_entries_saved = 0
        if dto.save_to_glossary_id:
            glossary = await GlossaryService._get_owned(dto.save_to_glossary_id, user_id, db)
        elif dto.create_glossary_name and dto.create_glossary_name.strip():
            glossary = PronunciationGlossaryModel(
                id=str(uuid.uuid4()),
                user_id=user_id,
                name=dto.create_glossary_name.strip(),
                description="Created from Full-Novel Pronunciation Audit",
                genre_tag="Novel Audit",
            )
            db.add(glossary)
            await db.flush()

        if glossary and approved:
            existing_g_rows = (
                await db.execute(
                    select(GlossaryEntryModel.phrase).where(
                        GlossaryEntryModel.glossary_id == glossary.id
                    )
                )
            ).all()
            existing_g_phrases = {r[0].strip().lower() for r in existing_g_rows if r[0]}
            for item in approved:
                phrase = str(item["phrase"]).strip()
                if phrase.lower() in existing_g_phrases:
                    continue
                db.add(
                    GlossaryEntryModel(
                        id=str(uuid.uuid4()),
                        glossary_id=glossary.id,
                        phrase=phrase,
                        override_type="respelling",
                        replacement=str(item["replacement"]).strip(),
                        ipa_value=item.get("ipa") or None,
                        cmu_value=item.get("cmu") or None,
                        match_case=bool(item.get("match_case", True)),
                        category=item.get("category"),
                        sample_sentence=item.get("example_sentence"),
                    )
                )
                existing_g_phrases.add(phrase.lower())
                glossary_entries_saved += 1

            # Ensure project is linked to this glossary
            existing_link = (
                await db.execute(
                    select(ProjectGlossaryLinkModel).where(
                        ProjectGlossaryLinkModel.project_id == job.project_id,
                        ProjectGlossaryLinkModel.glossary_id == glossary.id,
                    )
                )
            ).scalar_one_or_none()
            if not existing_link:
                db.add(
                    ProjectGlossaryLinkModel(
                        id=str(uuid.uuid4()),
                        project_id=job.project_id,
                        glossary_id=glossary.id,
                    )
                )

        job.status = "applied"
        job.current_step = f"Applied {rules_created + rules_updated} rules"
        await db.commit()

        return AuditApplyResponse(
            audit_id=job.id,
            project_id=job.project_id,
            rules_created=rules_created,
            rules_updated=rules_updated,
            total_occurrences_covered=total_occ,
            glossary_id=glossary.id if glossary else None,
            glossary_name=glossary.name if glossary else None,
            glossary_entries_saved=glossary_entries_saved,
        )

    @staticmethod
    async def _get_owned(
        audit_id: str, user_id: str, db: AsyncSession
    ) -> PronunciationAuditJobModel:
        job = await db.get(PronunciationAuditJobModel, audit_id)
        if not job or job.user_id != user_id:
            raise NotFoundError(f"Pronunciation audit '{audit_id}' not found")
        return job
