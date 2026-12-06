"""Inline SSML-Lite Prosody Parser, Mid-Segment Pauses & Bracket-Safe Chunker.

Provides clean-room, zero-dependency inline performance markup for Novelova scripts:
- `[pause]` (500ms default), `[pause 650ms]`, `[pause 1.2s]` -> exact silence spans
- `[slow]...[/slow]` -> deliberate/solemn speed span (0.84x)
- `[fast]...[/fast]` -> urgent/snappy speed span (1.16x)
- `[emphasis]...[/emphasis]` -> emphasized clarity span (0.94x + presence boost)
- `[spell]...[/spell]` -> letter-by-letter spoken expansion (e.g. "X-9-A-7" -> "X, nine, A, seven")
- `split_text_bracket_safe()` -> sentence/clause chunker that never splits inside `[...]` tags
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import Any, Literal

MIN_INLINE_PAUSE_MS = 0
MAX_INLINE_PAUSE_MS = 10000
DEFAULT_INLINE_PAUSE_MS = 500

SLOW_SPEED_FACTOR = 0.84
FAST_SPEED_FACTOR = 1.16
EMPHASIS_SPEED_FACTOR = 0.94

# Fixed-alternation, ReDoS-safe token scanner for inline SSML-lite markup
_SSML_TOKEN_RE = re.compile(
    r"\[pause(?:\s+(\d+(?:\.\d+)?)\s*(ms|s))?\]"
    r"|\[(slow|fast|emphasis|spell)\](.*?)\[/\3\]",
    flags=re.IGNORECASE | re.DOTALL,
)

# Any bracket tag (used to protect tags from mid-tag chunk splitting)
_ANY_BRACKET_TAG_RE = re.compile(r"\[[^\[\]\n]{1,64}\]")

_DIGIT_WORDS: dict[str, str] = {
    "0": "zero",
    "1": "one",
    "2": "two",
    "3": "three",
    "4": "four",
    "5": "five",
    "6": "six",
    "7": "seven",
    "8": "eight",
    "9": "nine",
}

_ABBR_RE = re.compile(
    r"\b(Adm|Capt|Cmdr|Col|Cpl|Dr|Esq|Gen|Lt|Maj|Mr|Mrs|Ms|Pfc|Pvt|Sgt|Spc|Mt|vs|U\.S|U\.K)\.",
    flags=re.IGNORECASE,
)

# Strict validator for LLM-proposed [spell] tokens:
# Accepts hyphenated single-letter spellings (e.g. A-E-G-I-S, S-T-O-P) or compact alphanumeric
# codes containing at least one digit (e.g. X-9-A-7, B7-4K, MK-42). Rejects ordinary words.
_STRICT_HYPHEN_SPELL_RE = re.compile(r"^[A-Za-z](?:-[A-Za-z]){2,15}$")
_STRICT_ALNUM_CODE_RE = re.compile(r"^(?=.*[A-Za-z])(?=.*\d)[A-Za-z0-9][A-Za-z0-9\-/]{1,19}$")

MIN_LLM_INLINE_PAUSE_MS = 350
MAX_LLM_INLINE_PAUSE_MS = 1200
MAX_LLM_SPELL_TOKENS = 3


@dataclass(frozen=True)
class ProsodySpan:
    kind: Literal["speech", "pause"]
    text: str = ""
    pause_ms: int = 0
    speed: float = 1.0
    emphasis: bool = False
    spelled: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def expand_spelled_text(raw: str) -> str:
    """Expand a `[spell]...[/spell]` payload into crisp letter-by-letter spoken form.

    Examples:
      "X-9-A-7" -> "X, nine, A, seven"
      "A-E-G-I-S" -> "A, E, G, I, S"
      "NASA" -> "N, A, S, A"
    """
    tokens: list[str] = []
    for ch in (raw or "").strip():
        if ch.isalpha():
            tokens.append(ch.upper())
        elif ch in _DIGIT_WORDS:
            tokens.append(_DIGIT_WORDS[ch])
        elif ch in ("-", "_", "/", " "):
            continue
        elif ch == ".":
            tokens.append("dot")
    return ", ".join(tokens)


def _parse_pause_ms(raw_num: str | None, unit: str | None) -> int:
    if not raw_num:
        return DEFAULT_INLINE_PAUSE_MS
    val = float(raw_num)
    ms = int(round(val * 1000.0)) if (unit or "").lower() == "s" else int(round(val))
    return max(MIN_INLINE_PAUSE_MS, min(MAX_INLINE_PAUSE_MS, ms))


def parse_ssml_lite(text: str) -> list[ProsodySpan]:
    """Parse inline SSML-lite tags into an ordered sequence of `ProsodySpan` objects.

    Supports nested `[spell]` inside `[slow]`/`[fast]`/`[emphasis]` as well as
    mid-segment `[pause ...]` markers inside or outside prosody blocks.
    """
    if not text or not text.strip():
        return []

    spans: list[ProsodySpan] = []

    def _emit_speech(
        chunk: str,
        *,
        speed: float = 1.0,
        emphasis: bool = False,
        spelled: bool = False,
    ) -> None:
        cleaned = re.sub(r"\s+", " ", chunk).strip()
        if not cleaned:
            return
        # Merge adjacent identical neutral/styled speech spans
        if (
            spans
            and spans[-1].kind == "speech"
            and spans[-1].speed == speed
            and spans[-1].emphasis == emphasis
            and spans[-1].spelled == spelled
        ):
            prev = spans[-1]
            spans[-1] = ProsodySpan(
                kind="speech",
                text=f"{prev.text} {cleaned}",
                speed=speed,
                emphasis=emphasis,
                spelled=spelled,
            )
        else:
            spans.append(
                ProsodySpan(
                    kind="speech",
                    text=cleaned,
                    speed=speed,
                    emphasis=emphasis,
                    spelled=spelled,
                )
            )

    def _walk(
        src: str,
        *,
        speed: float = 1.0,
        emphasis: bool = False,
    ) -> None:
        pos = 0
        for m in _SSML_TOKEN_RE.finditer(src):
            if m.start() > pos:
                _emit_speech(src[pos : m.start()], speed=speed, emphasis=emphasis)

            tag_name = m.group(3)
            if tag_name is None:
                # [pause ...]
                pause_ms = _parse_pause_ms(m.group(1), m.group(2))
                if pause_ms > 0:
                    spans.append(ProsodySpan(kind="pause", pause_ms=pause_ms))
            else:
                tag_lower = tag_name.lower()
                inner = m.group(4) or ""
                if tag_lower == "spell":
                    spelled_txt = expand_spelled_text(inner)
                    if spelled_txt:
                        _emit_speech(
                            spelled_txt,
                            speed=min(speed, 0.92),
                            emphasis=emphasis,
                            spelled=True,
                        )
                elif tag_lower == "slow":
                    _walk(inner, speed=SLOW_SPEED_FACTOR, emphasis=emphasis)
                elif tag_lower == "fast":
                    _walk(inner, speed=FAST_SPEED_FACTOR, emphasis=emphasis)
                elif tag_lower == "emphasis":
                    _walk(
                        inner,
                        speed=speed if speed != 1.0 else EMPHASIS_SPEED_FACTOR,
                        emphasis=True,
                    )
            pos = m.end()

        if pos < len(src):
            _emit_speech(src[pos:], speed=speed, emphasis=emphasis)

    _walk(text)
    return spans


def strip_ssml_lite_tags(text: str) -> str:
    """Return plain spoken text with all SSML-lite tags stripped and `[spell]` expanded."""
    parts = [s.text for s in parse_ssml_lite(text) if s.kind == "speech" and s.text]
    return " ".join(parts)


def has_ssml_lite_tags(text: str) -> bool:
    """Return True if the text contains any inline SSML-lite prosody or pause tag."""
    return bool(text and _SSML_TOKEN_RE.search(text))


def split_text_bracket_safe(text: str, max_chars: int = 260) -> list[str]:
    """Split text into TTS chunks on sentence/clause boundaries without ever cutting inside `[...]` tags."""
    if not text:
        return []
    if len(text) <= max_chars:
        return [text.strip()] if text.strip() else []

    # Protect all [...] tags with opaque single-token placeholders so regex splits never slice them
    tag_map: dict[str, str] = {}

    def _protect_tag(m: re.Match[str]) -> str:
        key = f"__BRTAG{len(tag_map)}__"
        tag_map[key] = m.group(0)
        return key

    def _restore_tags(s: str) -> str:
        for k, v in tag_map.items():
            s = s.replace(k, v)
        return s

    protected = _ANY_BRACKET_TAG_RE.sub(_protect_tag, text)
    protected = _ABBR_RE.sub(lambda m: m.group(0).replace(".", "__ABBRDOT__"), protected)

    units: list[str] = []
    for raw_line in re.split(r"\n+", protected):
        line = raw_line.strip()
        if not line:
            continue
        for sent in re.split(r"(?<=[.!?])\s+", line):
            s = _restore_tags(sent.replace("__ABBRDOT__", ".")).strip()
            if not s:
                continue
            if len(s) <= max_chars:
                units.append(s)
                continue
            # Re-protect for clause splitting
            s_prot = _ANY_BRACKET_TAG_RE.sub(_protect_tag, s)
            for clause in re.split(r"(?<=[,;:])\s+", s_prot):
                cl = _restore_tags(clause).strip()
                if not cl:
                    continue
                if len(cl) <= max_chars:
                    units.append(cl)
                else:
                    # Word split on tag-protected tokens so spaces inside `[pause 650ms]` are never split
                    cl_prot = _ANY_BRACKET_TAG_RE.sub(_protect_tag, cl)
                    w_curr = ""
                    for word in cl_prot.split():
                        word_restored = _restore_tags(word)
                        if w_curr and len(w_curr) + 1 + len(word_restored) <= max_chars:
                            w_curr = f"{w_curr} {word_restored}"
                        elif w_curr:
                            units.append(w_curr)
                            w_curr = word_restored
                        else:
                            w_curr = word_restored
                    if w_curr:
                        units.append(w_curr)

    chunks: list[str] = []
    curr = ""
    for unit in units:
        if curr and len(curr) + 1 + len(unit) > max_chars:
            chunks.append(curr.strip())
            curr = unit
        else:
            curr = f"{curr} {unit}".strip() if curr else unit
    if curr:
        chunks.append(curr.strip())
    return chunks or [text.strip()]


def sanitize_structured_prosody_hints(
    segment_text: str,
    raw_spell_tokens: Any = None,
    raw_inline_pause: Any = None,
) -> dict[str, Any]:
    """Validate LLM-proposed structured prosody hints without ever mutating `segment_text`.

    Guardrails:
    - `spell_tokens`: max 3, each must exist verbatim in `segment_text` and match a strict
      hyphenated-letter spelling (e.g. `A-E-G-I-S`) or alphanumeric code (e.g. `X-9-A-7`).
      Ordinary English words and character names are strictly rejected.
    - `inline_pause`: at most 1 per segment (`{"after_text": str, "pause_ms": int}`), where
      `after_text` exists verbatim mid-segment (not at the very end) and `pause_ms` is
      clamped to 350..1200 ms.
    """
    src = segment_text or ""
    hints: dict[str, Any] = {}

    if isinstance(raw_spell_tokens, list) and src:
        valid_tokens: list[str] = []
        for item in raw_spell_tokens:
            if not isinstance(item, str):
                continue
            tok = item.strip()
            if not tok or tok in valid_tokens:
                continue
            if not (_STRICT_HYPHEN_SPELL_RE.match(tok) or _STRICT_ALNUM_CODE_RE.match(tok)):
                continue
            if tok in src:
                valid_tokens.append(tok)
                if len(valid_tokens) >= MAX_LLM_SPELL_TOKENS:
                    break
        if valid_tokens:
            hints["spell_tokens"] = valid_tokens

    if isinstance(raw_inline_pause, dict) and src:
        after_text = raw_inline_pause.get("after_text")
        raw_ms = raw_inline_pause.get("pause_ms")
        if isinstance(after_text, str):
            anchor = after_text.strip()
            if 2 <= len(anchor) <= 80 and "[" not in anchor and "]" not in anchor:
                idx = src.find(anchor)
                # Must appear strictly mid-segment (at least 4 chars of spoken text remaining after anchor)
                if idx >= 0 and (idx + len(anchor)) <= (len(src.rstrip()) - 4):
                    try:
                        ms = int(round(float(raw_ms if raw_ms is not None else 600)))
                    except (TypeError, ValueError):
                        ms = 600
                    ms = max(MIN_LLM_INLINE_PAUSE_MS, min(MAX_LLM_INLINE_PAUSE_MS, ms))
                    hints["inline_pause"] = {"after_text": anchor, "pause_ms": ms}

    return hints


def apply_structured_prosody_hints(text: str, emotion_profile: dict[str, Any] | None) -> str:
    """Non-destructively inject validated `spell_tokens` and `inline_pause` from `emotion_profile`
    into a synthesis-time copy of `text` right before SSML-lite parsing.
    """
    if not text or not isinstance(emotion_profile, dict):
        return text

    out = text
    spell_tokens = emotion_profile.get("spell_tokens")
    if isinstance(spell_tokens, list):
        for tok in spell_tokens:
            if not isinstance(tok, str) or not tok.strip():
                continue
            clean_tok = tok.strip()
            if f"[spell]{clean_tok}[/spell]" in out:
                continue
            out = re.sub(
                rf"(?<!\[spell\]){re.escape(clean_tok)}(?!\[/spell\])",
                f"[spell]{clean_tok}[/spell]",
                out,
                count=1,
            )

    inline_pause = emotion_profile.get("inline_pause")
    if isinstance(inline_pause, dict):
        anchor = inline_pause.get("after_text")
        ms = inline_pause.get("pause_ms")
        if isinstance(anchor, str) and anchor.strip() and isinstance(ms, (int, float)):
            clean_anchor = anchor.strip()
            clamped_ms = max(MIN_LLM_INLINE_PAUSE_MS, min(MAX_LLM_INLINE_PAUSE_MS, int(round(ms))))
            idx = out.find(clean_anchor)
            if idx >= 0 and "[pause" not in out[idx : idx + len(clean_anchor) + 16]:
                insert_at = idx + len(clean_anchor)
                out = f"{out[:insert_at]} [pause {clamped_ms}ms]{out[insert_at:]}"

    return out
