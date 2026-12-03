"""Standardized 4-line genre evaluation packs for Voice & Model A/B Arena (Phase 3)
and Phase 4 `audio.cpp` vs. Python throughput/fidelity benchmarks.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class ArenaEvalLine:
    id: str
    role: str  # "narration" | "dialogue" | "whisper" | "proper_nouns"
    label: str
    text: str
    emotion: str | None = None


@dataclass(frozen=True)
class ArenaEvalPack:
    id: str
    name: str
    genre: str
    description: str
    lines: tuple[ArenaEvalLine, ...]

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "genre": self.genre,
            "description": self.description,
            "lines": [asdict(line) for line in self.lines],
        }


ARENA_EVAL_PACKS: dict[str, ArenaEvalPack] = {
    "litrpg_fantasy": ArenaEvalPack(
        id="litrpg_fantasy",
        name="Dark LitRPG & Epic Fantasy",
        genre="LitRPG / Fantasy",
        description="Tests atmospheric narration, combat dialogue, tense whispers, and system-prompt proper nouns.",
        lines=(
            ArenaEvalLine(
                id="line_1",
                role="narration",
                label="Narration & Cadence",
                text="Beneath the shattered citadel, the ash-choked wind carried the distant hum of an awakening dungeon core.",
                emotion=None,
            ),
            ArenaEvalLine(
                id="line_2",
                role="dialogue",
                label="Intense Dialogue",
                text="Hold the breach! If that obsidian colossus crosses the threshold, none of us will see dawn!",
                emotion="[shouting]",
            ),
            ArenaEvalLine(
                id="line_3",
                role="whisper",
                label="Whispered / Emotional",
                text="Don't breathe. It isn't hunting by sight—it's listening to our heartbeats.",
                emotion="[whispering]",
            ),
            ArenaEvalLine(
                id="line_4",
                role="proper_nouns",
                label="Proper Nouns & System Stats",
                text="System Alert: Kaelen Vaelor has unlocked Aether-Forged Sovereign, Rank S-Minus, Level 47.",
                emotion=None,
            ),
        ),
    ),
    "thriller_noir": ArenaEvalPack(
        id="thriller_noir",
        name="Mystery & Psychological Thriller",
        genre="Thriller / Noir",
        description="Tests restrained tension, sharp interrogation dialogue, hushed paranoia, and dates/names.",
        lines=(
            ArenaEvalLine(
                id="line_1",
                role="narration",
                label="Narration & Pacing",
                text="Rain ticked against the third-floor window like impatient fingers while the recorder spun silently on the desk.",
                emotion=None,
            ),
            ArenaEvalLine(
                id="line_2",
                role="dialogue",
                label="Sharp Confrontation",
                text="You signed the manifest at two-fourteen in the morning, Detective—don't tell me you weren't in that warehouse!",
                emotion="[angry]",
            ),
            ArenaEvalLine(
                id="line_3",
                role="whisper",
                label="Hushed Paranoia",
                text="Check the lock again. Someone moved the envelope while we were in the hallway.",
                emotion="[whispering]",
            ),
            ArenaEvalLine(
                id="line_4",
                role="proper_nouns",
                label="Names, Places & Numbers",
                text="Case file 804-B links Dr. Henrik Lindqvist to the Zurich-Geneva express on November 19th.",
                emotion=None,
            ),
        ),
    ),
    "romance_drama": ArenaEvalPack(
        id="romance_drama",
        name="Contemporary Drama & Dialogue",
        genre="Drama / Fiction",
        description="Tests warm narrative flow, natural conversational rhythm, vulnerable emotion, and subtle pauses.",
        lines=(
            ArenaEvalLine(
                id="line_1",
                role="narration",
                label="Warm Narration",
                text="The cafe smelled of roasted cardamom and wet wool, and for the first time in months, she didn't check the clock.",
                emotion=None,
            ),
            ArenaEvalLine(
                id="line_2",
                role="dialogue",
                label="Natural Banter",
                text="Wait—you drove four hours through a snowstorm just to return a paperback you didn't even finish?",
                emotion="[amused]",
            ),
            ArenaEvalLine(
                id="line_3",
                role="whisper",
                label="Vulnerable Moment",
                text="I kept the ticket stub in my coat pocket all winter, just in case you changed your mind.",
                emotion="[softly]",
            ),
            ArenaEvalLine(
                id="line_4",
                role="proper_nouns",
                label="Names & Cadence",
                text="By Friday evening, Claire and Mateo were already halfway past Montpelier on Route 89.",
                emotion=None,
            ),
        ),
    ),
}
