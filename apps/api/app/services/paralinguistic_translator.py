"""Cross-Engine Paralinguistic Tag Translator for Novelova TTS Workers.

Translates Novelova's canonical bracketed paralinguistic cues (`[laugh]`, `[sigh]`, `[gasp]`,
`[groan]`, `[chuckle]`, `[cough]`, `[sniff]`, `[shush]`, `[clear_throat]`) cleanly per TTS
engine so:
- Chatterbox Turbo receives its exact native bracket syntax.
- Fish Audio S2 Pro receives its exact native parenthetical cues (`(laughing)`, `(sighing)`, ...).
- Qwen3-TTS and CosyVoice-3 receive clean spoken text (zero spoken-tag leaks!) PLUS an
  extracted natural-language style/delivery instruction.
- Kokoro and IndexTTS 2.5 receive clean spoken text with normalized spacing and punctuation.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

CANONICAL_TAGS: tuple[str, ...] = (
    "laugh",
    "sigh",
    "gasp",
    "groan",
    "chuckle",
    "cough",
    "sniff",
    "shush",
    "clear_throat",
)

_TAG_ALIAS_MAP: dict[str, str] = {
    "laugh": "laugh",
    "laughs": "laugh",
    "laughing": "laugh",
    "sigh": "sigh",
    "sighs": "sigh",
    "sighing": "sigh",
    "gasp": "gasp",
    "gasps": "gasp",
    "gasping": "gasp",
    "groan": "groan",
    "groans": "groan",
    "groaning": "groan",
    "chuckle": "chuckle",
    "chuckles": "chuckle",
    "chuckling": "chuckle",
    "cough": "cough",
    "coughs": "cough",
    "coughing": "cough",
    "sniff": "sniff",
    "sniffs": "sniff",
    "sniffling": "sniff",
    "shush": "shush",
    "shh": "shush",
    "clear_throat": "clear_throat",
    "clear throat": "clear_throat",
    "clears throat": "clear_throat",
    "ahem": "clear_throat",
}

_CHATTERBOX_TAG_MAP: dict[str, str] = {
    "laugh": "[laugh]",
    "sigh": "[sigh]",
    "gasp": "[gasp]",
    "groan": "[groan]",
    "chuckle": "[chuckle]",
    "cough": "[cough]",
    "sniff": "[sniff]",
    "shush": "[shush]",
    "clear_throat": "[clear throat]",
}

_FISH_S2_TAG_MAP: dict[str, str] = {
    "laugh": "(laughing)",
    "sigh": "(sighing)",
    "gasp": "(gasping)",
    "groan": "(groaning)",
    "chuckle": "(chuckling)",
    "cough": "(coughing)",
    "sniff": "(sniffling)",
    "shush": "(whispering)",
    "clear_throat": "(clearing throat)",
}

_INSTRUCT_PHRASE_MAP: dict[str, str] = {
    "laugh": "a light laugh",
    "sigh": "a soft sigh",
    "gasp": "a sharp gasp",
    "groan": "a low groan",
    "chuckle": "a subtle chuckle",
    "cough": "a brief cough",
    "sniff": "a quiet sniff",
    "shush": "a hushed whisper",
    "clear_throat": "a brief throat clear",
}

_BRACKET_CUE_RE = re.compile(r"\[([a-zA-Z_ -]{2,24})\]")


@dataclass(frozen=True, slots=True)
class ParalinguisticTranslation:
    text: str
    style_instruction: str | None
    extracted_tags: tuple[str, ...]
    engine: str


def _normalize_spacing_after_strip(text: str) -> str:
    cleaned = re.sub(r"[ \t]{2,}", " ", text)
    # Remove stray space before closing punctuation left by tag removal
    cleaned = re.sub(r"\s+([,.;:!?])", r"\1", cleaned)
    # Clean opening quote followed by space: `"  Hello` -> `"Hello`
    cleaned = re.sub(r'(["“‘])\s+', r"\1", cleaned)
    return cleaned.strip()


def translate_paralinguistic_tags(
    text: str,
    tts_model: str,
    active_tags: dict[str, bool] | None = None,
    *,
    paralinguistic_enabled: bool = True,
) -> ParalinguisticTranslation:
    """Translate or strip canonical paralinguistic tags for the target TTS engine."""
    if not text:
        return ParalinguisticTranslation(
            text="",
            style_instruction=None,
            extracted_tags=(),
            engine=(tts_model or "").lower().strip(),
        )

    engine = (tts_model or "qwen3-tts").lower().strip()
    extracted: list[str] = []

    def _is_tag_active(canonical: str) -> bool:
        if not paralinguistic_enabled:
            return False
        if active_tags is None:
            return True
        return bool(active_tags.get(canonical, True))

    def _replace(match: re.Match[str]) -> str:
        raw_inner = match.group(1).strip().lower()
        canonical = _TAG_ALIAS_MAP.get(raw_inner)
        if canonical is None:
            # Leave non-paralinguistic brackets (e.g. LitRPG `[SYSTEM: HP 12/400]`) untouched
            return match.group(0)

        if not _is_tag_active(canonical):
            return " "

        if canonical not in extracted:
            extracted.append(canonical)

        if engine in ("chatterbox-turbo", "chatterbox"):
            return _CHATTERBOX_TAG_MAP[canonical]
        if engine in ("fish-speech-s2", "fish-speech", "fish-s2"):
            return _FISH_S2_TAG_MAP[canonical]
        # qwen3-tts, cosyvoice-3, kokoro, indextts-2.5 -> strip from spoken text so it's never read aloud
        return " "

    out_text = _BRACKET_CUE_RE.sub(_replace, text)
    out_text = _normalize_spacing_after_strip(out_text)

    style_instruction: str | None = None
    if extracted and engine in ("qwen3-tts", "cosyvoice-3"):
        phrases = [_INSTRUCT_PHRASE_MAP[t] for t in extracted if t in _INSTRUCT_PHRASE_MAP]
        if phrases:
            joined = (
                phrases[0]
                if len(phrases) == 1
                else ", ".join(phrases[:-1]) + f" and {phrases[-1]}"
            )
            style_instruction = f"Deliver naturally with {joined}."

    return ParalinguisticTranslation(
        text=out_text,
        style_instruction=style_instruction,
        extracted_tags=tuple(extracted),
        engine=engine,
    )
