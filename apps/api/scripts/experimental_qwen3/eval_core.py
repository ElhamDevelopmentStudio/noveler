"""Experimental Qwen3-TTS Voice Adaptation Evaluation Core (Spec 5B v2.1).

Strictly isolated from production synthesis pipelines. Provides:
1. Standardized 10-category, 100-line audiobook benchmark suite.
2. Automated Dataset Quality Gate (speaker similarity, Whisper WER, duration,
   clipping, and silence hygiene) for synthetic/uploaded training samples.
3. Leakage-free session/utterance-grouped train/val splitting.
4. Baseline-calibrated per-metric promotion scorecard (individual gates; no
   aggregate score can mask a speaker-identity or pronunciation regression).
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class BenchmarkLine:
    id: str
    category: str
    text: str
    vocal_direction: str
    is_short_utterance: bool = False


# 10 categories x 10 lines = 100 standardized audiobook evaluation lines
BENCHMARK_CATEGORIES: tuple[str, ...] = (
    "neutral_narration",
    "sadness_grief",
    "anger_frustration",
    "fear_tension",
    "whispering_soft",
    "excitement_happiness",
    "short_dialogue",
    "long_dialogue",
    "cross_emotion_identity",
    "difficult_vocabulary",
)

_RAW_BENCHMARK_SPECS: dict[str, list[tuple[str, str]]] = {
    "neutral_narration": [
        (
            "The harbor fog lifted just before noon, revealing the weathered hulls of three merchant vessels.",
            "Calm narration.",
        ),
        (
            "Elena folded the parchment twice and slid it beneath the brass paperweight.",
            "Neutral, even narration.",
        ),
        (
            "Along the northern ridge, pine needles carpeted the narrow stone stairs.",
            "Measured narration.",
        ),
        (
            "A faint draft stirred the tapestries hanging beside the arched doorway.",
            "Quiet, steady narration.",
        ),
        (
            "Marcus checked his pocket watch and turned down the cobblestone lane.",
            "Calm narration.",
        ),
        (
            "The archive smelled of cedarwood, dry ink, and decades of undisturbed dust.",
            "Warm, measured narration.",
        ),
        ("By dusk the rain had slowed to a fine mist over the courtyard.", "Even narration."),
        ("Three iron lanterns burned at the entrance to the lower vault.", "Steady narration."),
        ("She set the ceramic cup on the saucer without making a sound.", "Calm narration."),
        ("The ledger remained open to the final page of autumn accounts.", "Neutral narration."),
    ],
    "sadness_grief": [
        (
            "We promised we would come back before winter, and now the house is empty.",
            "Quiet sorrow, voice wavering.",
        ),
        ("I kept his compass in my coat pocket for seven years.", "Soft grief, slow delivery."),
        ("There is nothing left of the orchard where we used to sit.", "Heavy, somber tone."),
        ("She did not even get to hear the bells ring one last time.", "Tearful, breathy sorrow."),
        ("I am sorry I could not reach the bridge before it fell.", "Regretful, voice cracking."),
        ("Every chair at this table still reminds me of his laugh.", "Melancholic, quiet."),
        ("You do not have to pretend it does not hurt anymore.", "Tender grief, soft delivery."),
        ("The letter arrived three days after the ship went down.", "Hollow, subdued sorrow."),
        ("I thought we had more time.", "Quiet, broken voice."),
        ("Leave the lantern burning anyway, just in case.", "Weary, resigned sadness."),
    ],
    "anger_frustration": [
        (
            "You knew the seal was broken and you sent them down there anyway!",
            "Furious, sharp delivery.",
        ),
        ("Do not stand there telling me this was an unavoidable mistake!", "Cold anger, clipped."),
        (
            "I warned the council three times before the floodgates failed.",
            "Bitter frustration, tight voice.",
        ),
        ("Take your hand off the ledger before I call the watch.", "Low, threatening fury."),
        ("How many more names have to vanish before you open your eyes?", "Exasperated, forceful."),
        ("Enough! Not another word about patience or protocol!", "Explosive anger, loud."),
        ("You traded their safety for a signature on a piece of paper.", "Scathing, tight fury."),
        (
            "Get out of my study and do not come back until you have answers.",
            "Commanding anger, sharp.",
        ),
        (
            "I am tired of cleaning up the ruins you leave behind.",
            "Exhausted frustration, gravelly.",
        ),
        ("Never lie to me about the vault again.", "Icy, controlled rage."),
    ],
    "fear_tension": [
        (
            "Did you hear that? Something is moving behind the inner wall.",
            "Tense, breathless fear.",
        ),
        ("Do not look down—just keep your feet on the narrow ledge.", "Urgent, strained whisper."),
        (
            "The lock just clicked from the outside; we are trapped in here.",
            "Panicked, rapid delivery.",
        ),
        (
            "Stay back from the water, the current is pulling under the pilings.",
            "Alarmed, tight voice.",
        ),
        (
            "Someone has been in this room within the last five minutes.",
            "Suspicious, hushed tension.",
        ),
        (
            "If the lantern goes out now, we will never find the stairwell.",
            "Fearful, voice trembling.",
        ),
        ("Put the blade down slowly and step away from the window.", "Taut, guarded warning."),
        ("The footsteps stopped right outside the door.", "Breathless, terrified whisper."),
        ("We do not have a second to spare—move!", "Urgent, high tension."),
        (
            "Whatever woke beneath the catacombs is climbing toward us.",
            "Dread-filled, shaking voice.",
        ),
    ],
    "whispering_soft": [
        (
            "Keep your voice down; the guards change shift at the top of the hour.",
            "Hushed whisper, close mic.",
        ),
        ("I hid the spare key under the loose tile beside the hearth.", "Conspiratorial whisper."),
        (
            "Do not wake the children—we leave as soon as the carriage arrives.",
            "Soft, gentle whisper.",
        ),
        ("Listen closely, because I can only say this once.", "Low, breathy whisper."),
        ("Count to ten after I slip through the side gate.", "Quiet, urgent whisper."),
        ("She is finally asleep; pull the curtain across the glass.", "Tender, hushed tone."),
        ("There is a second map sewn inside the lining of my cloak.", "Secretive whisper."),
        ("Wait until the lantern passes the corner before you breathe.", "Barely audible whisper."),
        ("Thank you for staying when everyone else left.", "Soft, intimate warmth."),
        ("Just follow the sound of my voice in the dark.", "Calm, soothing whisper."),
    ],
    "excitement_happiness": [
        (
            "We found it! The astrolabe is completely intact after two centuries!",
            "Bright excitement, energetic.",
        ),
        (
            "I cannot believe the signal actually reached the northern tower!",
            "Joyful, enthusiastic.",
        ),
        (
            "Look at the skyline—the whole harbor is lit up for the festival!",
            "Warm, delighted energy.",
        ),
        ("You passed the examination on the very first attempt!", "Triumphant, cheerful."),
        ("Open the crates—the printing press arrived two weeks early!", "Eager, upbeat delivery."),
        ("That was the sharpest deduction I have heard all year!", "Amused, warm delight."),
        ("The storm cleared right in time for the launch!", "Relieved, bright joy."),
        ("Come quickly, you have to see what the telescope picked up!", "Animated, eager energy."),
        ("We actually pulled it off without losing a single page!", "Elated, laughing warmth."),
        ("Here is to a brand new chapter for all of us.", "Warm, celebratory tone."),
    ],
    "short_dialogue": [
        ("No!", "Sharp refusal."),
        ("Wait.", "Urgent halt."),
        ("Hmm.", "Thoughtful hum."),
        ("Really?", "Skeptical rise."),
        ("Go!", "Crisp command."),
        ("Stop.", "Firm warning."),
        ("Why?", "Quiet disbelief."),
        ("Here.", "Flat, brief."),
        ("Fine.", "Clipped annoyance."),
        ("Run!", "Panicked shout."),
    ],
    "long_dialogue": [
        (
            "If we cross the aqueduct before moonrise, we can bypass the customs checkpoint altogether, reach the old observatory by midnight, and still have two hours to decipher the brass plates before the envoy arrives.",
            "Measured, strategic delivery.",
        ),
        (
            "You keep asking why I never returned to the capital, as if the answer were simple, when every single street in that city reminds me of the night the council burned the eastern library to the ground.",
            "Bitter, building intensity.",
        ),
        (
            "Let me explain this once more so there is zero misunderstanding: the ledger does not list cargo weights, it lists coordinates, and every third entry corresponds to a hidden anchorage along the southern shoals.",
            "Crisp, analytical authority.",
        ),
        (
            "When my grandfather built this workshop, he insisted that every gear be cut by hand, because he believed a machine only keeps true time when the craftsman remembers every tooth he shaped.",
            "Warm, reflective storytelling.",
        ),
        (
            "Do not mistake my silence for agreement; I have listened to every proposal on this table, weighed the cost in both coin and lives, and concluded that your plan will collapse before the first week ends.",
            "Calm, firm authority.",
        ),
        (
            "We searched the upper gallery, the bell tower, the flooded cellar, and even the gardener's shed, yet the only clue left behind was a single silver cufflink wedged beneath the hearthstone.",
            "Focused, investigative pacing.",
        ),
        (
            "If the storm hits the breakwater at high tide, the lower warehouses will flood within twenty minutes, which means we need every wagon loaded and halfway up the hill before the first thunderclap.",
            "Urgent, decisive command.",
        ),
        (
            "I used to think courage meant never feeling afraid, until I watched a seventeen-year-old apprentice walk straight into a burning foundry to pull three strangers out through the smoke.",
            "Sincere, grounded emotion.",
        ),
        (
            "Before you sign that charter, read the seventh clause twice, because the wording grants the syndicate permanent salvage rights over every vessel that enters the strait under a foreign flag.",
            "Cautious, sharp warning.",
        ),
        (
            "Tomorrow morning the bells will ring, the merchants will open their shutters, and not one person in the square will ever know how close the entire city came to vanishing tonight.",
            "Quiet, awe-struck reflection.",
        ),
    ],
    "cross_emotion_identity": [
        ("The bronze compass still points true north.", "Calm, neutral."),
        ("The bronze compass still points true north!", "Triumphant, excited."),
        ("The bronze compass still points true north...", "Exhausted, somber."),
        ("The bronze compass still points true north.", "Hushed whisper."),
        ("The bronze compass still points true north!", "Angry, forceful."),
        ("I told you the gate would open at dawn.", "Dry, calm."),
        ("I told you the gate would open at dawn!", "Furious, clipped."),
        ("I told you the gate would open at dawn.", "Soft, relieved warmth."),
        ("I told you the gate would open at dawn...", "Fearful, trembling."),
        ("I told you the gate would open at dawn.", "Low, secretive whisper."),
    ],
    "difficult_vocabulary": [
        (
            "The archivist catalogued the palimpsest alongside an idiosyncratic Phoenician astrolabe.",
            "Clear, measured narration.",
        ),
        (
            "Archduke Deculein von Yukline addressed the subterranean conclave in crisp, unhurried syllables.",
            "Formal, authoritative.",
        ),
        (
            "The apothecary measured three drams of belladonna, myrrh, and pulverized lapis lazuli.",
            "Precise, calm delivery.",
        ),
        (
            "Simultaneous bioluminescent phenomena illuminated the stalactites above the subterranean archipelago.",
            "Clear, awed narration.",
        ),
        (
            "Colonel Beauregard's reconnaissance squadron navigated the labyrinthine fjords near Reykjavik.",
            "Crisp, steady narration.",
        ),
        (
            "Her ubiquitous skepticism undermined the sycophantic bureaucrat's labyrinthine memorandum.",
            "Dry, articulate tone.",
        ),
        (
            "The chronometer's escapement mechanism oscillated at precisely 28,800 vibrations per hour.",
            "Analytical, measured.",
        ),
        (
            "In 1894, Dr. Aloysius C. MacLeod published his treatise on acoustic resonance and timbre.",
            "Scholarly, even tone.",
        ),
        (
            "The kaleidoscope refracted cerulean, vermilion, and chartreuse prisms across the parquet floor.",
            "Warm, vivid narration.",
        ),
        (
            "Chiaroscuro shadows stretched across the cloister as the choir sang a hushed requiem.",
            "Somber, resonant narration.",
        ),
    ],
}


def build_100_line_benchmark() -> list[BenchmarkLine]:
    """Return the standardized 10-category, 100-line evaluation suite."""
    lines: list[BenchmarkLine] = []
    idx = 0
    for cat in BENCHMARK_CATEGORIES:
        entries = _RAW_BENCHMARK_SPECS[cat]
        for text, direction in entries:
            idx += 1
            lines.append(
                BenchmarkLine(
                    id=f"bench_{idx:03d}_{cat}",
                    category=cat,
                    text=text,
                    vocal_direction=direction,
                    is_short_utterance=(cat == "short_dialogue"),
                )
            )
    return lines


@dataclass
class DatasetSampleQuality:
    sample_id: str
    session_id: str
    speaker_similarity: float
    whisper_wer: float
    duration_sec: float
    max_peak_linear: float
    rms_dbfs: float
    text: str = ""


def filter_synthetic_dataset_samples(
    samples: Sequence[DatasetSampleQuality],
    *,
    min_speaker_similarity: float = 0.78,
    max_whisper_wer: float = 0.08,
    min_duration_sec: float = 0.5,
    max_duration_sec: float = 20.0,
    max_peak_linear: float = 0.99,
    min_rms_dbfs: float = -45.0,
) -> tuple[list[DatasetSampleQuality], list[dict[str, Any]]]:
    """Quality-gate synthetic/uploaded dataset samples before training."""
    accepted: list[DatasetSampleQuality] = []
    rejected: list[dict[str, Any]] = []

    for s in samples:
        reasons: list[str] = []
        if s.speaker_similarity < min_speaker_similarity:
            reasons.append(
                f"speaker_similarity {s.speaker_similarity:.3f} < {min_speaker_similarity}"
            )
        if s.whisper_wer > max_whisper_wer:
            reasons.append(f"whisper_wer {s.whisper_wer:.3f} > {max_whisper_wer}")
        if s.duration_sec < min_duration_sec or s.duration_sec > max_duration_sec:
            reasons.append(
                f"duration_sec {s.duration_sec:.2f} outside [{min_duration_sec}, {max_duration_sec}]"
            )
        if s.max_peak_linear >= max_peak_linear:
            reasons.append(f"clipping peak {s.max_peak_linear:.3f} >= {max_peak_linear}")
        if s.rms_dbfs < min_rms_dbfs:
            reasons.append(f"silence rms {s.rms_dbfs:.1f} dBFS < {min_rms_dbfs}")

        if reasons:
            rejected.append({"sample_id": s.sample_id, "reasons": reasons})
        else:
            accepted.append(s)

    return accepted, rejected


def split_by_session(
    samples: Sequence[DatasetSampleQuality],
    *,
    val_fraction: float = 0.15,
) -> tuple[list[DatasetSampleQuality], list[DatasetSampleQuality]]:
    """Deterministic leakage-free train/val split grouped strictly by `session_id`."""
    sessions = sorted({s.session_id for s in samples})
    if len(sessions) <= 1:
        return list(samples), []

    # Deterministic hash ordering by session_id so splits are reproducible without leakage
    ranked = sorted(sessions, key=lambda sid: hashlib.sha256(sid.encode("utf-8")).hexdigest())
    n_val = max(1, int(round(len(ranked) * max(0.05, min(0.4, val_fraction)))))
    if n_val >= len(ranked):
        n_val = len(ranked) - 1
    val_sessions = set(ranked[:n_val])

    train = [s for s in samples if s.session_id not in val_sessions]
    val = [s for s in samples if s.session_id in val_sessions]
    return train, val


@dataclass
class CandidateMetrics:
    name: str
    speaker_similarity: float
    whisper_wer: float
    short_utterance_eos_rate: float  # 0.0 - 1.0
    prosody_separation_score: float  # e.g., normalized F0/RMS delta between calm vs intense
    human_ab_win_rate: float | None  # 0.0 - 1.0 (optional blind human eval)
    artifact_count: int
    rtf: float
    peak_vram_mb: float
    training_seconds: float = 0.0


def evaluate_candidate_against_baseline(
    baseline: CandidateMetrics,
    candidate: CandidateMetrics,
    *,
    max_similarity_regression: float = 0.02,
    max_wer_regression: float = 0.01,
    min_eos_rate: float = 1.0,
    min_prosody_gain: float = 0.05,
    max_artifacts: int = 0,
) -> dict[str, Any]:
    """Evaluate a candidate against the existing zero-shot clone baseline using INDIVIDUAL gates.

    No aggregate score can override a failed individual gate (e.g., better emotion
    cannot hide a speaker-identity or pronunciation regression).
    """
    gates = {
        "speaker_similarity": candidate.speaker_similarity
        >= (baseline.speaker_similarity - max_similarity_regression),
        "pronunciation_wer": candidate.whisper_wer <= (baseline.whisper_wer + max_wer_regression),
        "short_utterance_eos": candidate.short_utterance_eos_rate >= min_eos_rate,
        "emotional_expression": candidate.prosody_separation_score
        >= (baseline.prosody_separation_score + min_prosody_gain),
        "zero_artifacts": candidate.artifact_count <= max_artifacts,
    }
    if candidate.human_ab_win_rate is not None:
        gates["human_ab_preference"] = candidate.human_ab_win_rate >= 0.55

    failed_gates = [k for k, ok in gates.items() if not ok]
    return {
        "candidate": candidate.name,
        "baseline": baseline.name,
        "promoted": len(failed_gates) == 0,
        "gates": gates,
        "failed_gates": failed_gates,
        "deltas": {
            "speaker_similarity": round(
                candidate.speaker_similarity - baseline.speaker_similarity, 4
            ),
            "whisper_wer": round(candidate.whisper_wer - baseline.whisper_wer, 4),
            "prosody_separation": round(
                candidate.prosody_separation_score - baseline.prosody_separation_score, 4
            ),
            "rtf_ratio": round(candidate.rtf / max(1e-6, baseline.rtf), 3),
        },
    }
