"""Phase 6: Advanced Audio Intelligence & Chapter Quality Control (Pillar 8).

Four independently testable, zero-external-dependency modules:
- 8A: 5-Step Speech QA Text Diff (`diff_expected_vs_transcript`) for ASR verification
- 8B: Acoustic PCM Analyzer (`analyze_pcm16_quality`) + Automated Chapter Quality Report
- 8C: Voice Reference Cleaning DSP (`clean_voice_reference_wav_bytes`) with A/B metrics
- 8D: ACX Mastering-First & Strictly Opt-In Neural SR Policy (`MASTERING_POLICY`)
"""

from __future__ import annotations

import difflib
import io
import math
import re
import wave
from array import array
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

from app.models.chapter import ChapterModel
from app.models.character import CharacterModel
from app.models.segment_take import SegmentTakeModel
from app.services.stem_reconstruction import float32_to_pcm16, pcm16_to_float32
from novelova_core.exceptions import NotFoundError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

IssueSeverity = Literal["error", "warning", "info"]

# 8D: Honest Mastering-First Policy (ACX/Audible first; Neural SR strictly opt-in)
MASTERING_POLICY: dict[str, Any] = {
    "acx_rms_target_min_dbfs": -23.0,
    "acx_rms_target_max_dbfs": -18.0,
    "acx_true_peak_ceiling_dbfs": -3.0,
    "neural_sr_default_enabled": False,
    "neural_sr_notice": (
        "Experimental: Neural super-resolution synthesizes plausible high-frequency energy "
        "above 12 kHz and does not recover missing acoustic detail. Always A/B preview on "
        "whispers and raspy character voices before enabling."
    ),
}

_WORD_RE = re.compile(r"[a-z0-9']+")


def _normalize_words(text: str) -> list[str]:
    clean = re.sub(r"\[[^\]]+\]", " ", text or "")  # strip emotion/foley bracket tags
    return _WORD_RE.findall(clean.lower())


# --- 8A: Independent ASR Transcript Diff & Discrepancy Flagging ---


@dataclass
class SpeechDiffResult:
    expected_word_count: int
    transcript_word_count: int
    wer: float
    missing_words: list[str]
    hallucinated_words: list[str]
    severity: IssueSeverity | Literal["ok"]
    summary: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def diff_expected_vs_transcript(expected_text: str, asr_transcript: str) -> SpeechDiffResult:
    """Compare expected spoken text against an independent ASR transcript (Step 2-3 of 5-step QA)."""
    exp = _normalize_words(expected_text)
    hyp = _normalize_words(asr_transcript)

    if not exp:
        return SpeechDiffResult(0, len(hyp), 0.0, [], hyp, "ok", "Empty expected text")

    matcher = difflib.SequenceMatcher(a=exp, b=hyp)
    missing: list[str] = []
    hallucinated: list[str] = []
    edits = 0

    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        elif tag == "delete":
            missing.extend(exp[i1:i2])
            edits += i2 - i1
        elif tag == "insert":
            hallucinated.extend(hyp[j1:j2])
            edits += j2 - j1
        elif tag == "replace":
            missing.extend(exp[i1:i2])
            hallucinated.extend(hyp[j1:j2])
            edits += max(i2 - i1, j2 - j1)

    wer = round(edits / float(len(exp)), 3)
    if wer >= 0.25 or len(missing) >= 4:
        sev: IssueSeverity | Literal["ok"] = "error"
        summary = f"High discrepancy (WER {wer:.0%}; {len(missing)} missing, {len(hallucinated)} extra words)"
    elif wer >= 0.10 or len(missing) >= 2:
        sev = "warning"
        summary = f"Minor discrepancy (WER {wer:.0%}; {len(missing)} missing, {len(hallucinated)} extra words)"
    else:
        sev = "ok"
        summary = f"Transcript matches script (WER {wer:.0%})"

    return SpeechDiffResult(
        expected_word_count=len(exp),
        transcript_word_count=len(hyp),
        wer=wer,
        missing_words=missing[:20],
        hallucinated_words=hallucinated[:20],
        severity=sev,
        summary=summary,
    )


# --- 8B: Acoustic PCM Analyzer & Automated Chapter Quality Reports ---


@dataclass
class AcousticQualityMetrics:
    duration_ms: int
    peak_dbfs: float
    rms_dbfs: float
    clipped_samples: int
    is_clipping: bool
    longest_internal_silence_ms: int
    has_long_silence: bool

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def analyze_pcm16_quality(
    pcm16: array,
    sample_rate: int = 24000,
    clip_threshold_dbfs: float = -0.3,
    long_silence_ms: int = 1500,
) -> AcousticQualityMetrics:
    """Inspect mono PCM16 samples for clipping, ACX loudness RMS, and long internal silences."""
    n = len(pcm16)
    if n == 0 or sample_rate <= 0:
        return AcousticQualityMetrics(0, -120.0, -120.0, 0, False, 0, False)

    inv = 1.0 / 32768.0
    clip_lin = 10.0 ** (clip_threshold_dbfs / 20.0)
    peak_lin = 0.0
    sum_sq = 0.0
    clipped = 0

    for s in pcm16:
        v = abs(s) * inv
        if v > peak_lin:
            peak_lin = v
        if v >= clip_lin:
            clipped += 1
        sum_sq += v * v

    rms_lin = math.sqrt(sum_sq / float(n))
    peak_dbfs = round(20.0 * math.log10(max(1e-6, peak_lin)), 2)
    rms_dbfs = round(20.0 * math.log10(max(1e-6, rms_lin)), 2)

    # Scan 20ms frames for internal silence spans (ignore leading/trailing silence)
    frame_len = max(1, int(round(sample_rate * 0.02)))
    sil_thresh_lin = 10.0 ** (-48.0 / 20.0)
    frame_active: list[bool] = []
    for start in range(0, n, frame_len):
        end = min(n, start + frame_len)
        f_sq = 0.0
        for i in range(start, end):
            v = pcm16[i] * inv
            f_sq += v * v
        f_rms = math.sqrt(f_sq / max(1, end - start))
        frame_active.append(f_rms >= sil_thresh_lin)

    first_active = next((i for i, a in enumerate(frame_active) if a), -1)
    last_active = next((i for i in range(len(frame_active) - 1, -1, -1) if frame_active[i]), -1)

    longest_sil_frames = 0
    if first_active >= 0 and last_active > first_active:
        run = 0
        for a in frame_active[first_active : last_active + 1]:
            if not a:
                run += 1
                if run > longest_sil_frames:
                    longest_sil_frames = run
            else:
                run = 0

    longest_sil_ms = longest_sil_frames * 20
    return AcousticQualityMetrics(
        duration_ms=int(round(n * 1000.0 / sample_rate)),
        peak_dbfs=peak_dbfs,
        rms_dbfs=rms_dbfs,
        clipped_samples=clipped,
        is_clipping=(peak_dbfs >= clip_threshold_dbfs or clipped >= 3),
        longest_internal_silence_ms=longest_sil_ms,
        has_long_silence=(longest_sil_ms >= long_silence_ms),
    )


@dataclass
class ChapterQualityIssue:
    id: str
    category: str  # "missing_audio" | "stale_take" | "duration_outlier" | "voice_attribution" | "foley_unresolved" | "master_sync"
    severity: IssueSeverity
    segment_id: str | None
    line_number: int | None
    title: str
    detail: str


@dataclass
class ChapterQualityReport:
    chapter_id: str
    chapter_number: int
    chapter_title: str
    score: int  # 0-100
    total_segments: int
    synthesized_segments: int
    error_count: int
    warning_count: int
    info_count: int
    issues: list[ChapterQualityIssue] = field(default_factory=list)
    mastering_policy: dict[str, Any] = field(default_factory=lambda: dict(MASTERING_POLICY))

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


async def generate_chapter_quality_report(
    project_id: str,
    chapter_id: str,
    db: AsyncSession,
) -> ChapterQualityReport:
    """Run automated chapter-level quality control checks across all segments and takes."""
    stmt = (
        select(ChapterModel)
        .where(ChapterModel.id == chapter_id, ChapterModel.project_id == project_id)
        .options(selectinload(ChapterModel.segments))
    )
    chapter = (await db.execute(stmt)).scalar_one_or_none()
    if not chapter:
        raise NotFoundError(f"Chapter '{chapter_id}' not found in project '{project_id}'")

    segs = sorted(chapter.segments or [], key=lambda s: s.order_index)
    seg_ids = [s.id for s in segs]

    takes_by_seg: dict[str, SegmentTakeModel] = {}
    if seg_ids:
        take_rows = (
            (
                await db.execute(
                    select(SegmentTakeModel).where(
                        SegmentTakeModel.segment_id.in_(seg_ids),
                        SegmentTakeModel.is_active == True,  # noqa: E712
                    )
                )
            )
            .scalars()
            .all()
        )
        takes_by_seg = {t.segment_id: t for t in take_rows}

    char_rows = (
        (await db.execute(select(CharacterModel).where(CharacterModel.project_id == project_id)))
        .scalars()
        .all()
    )
    char_by_id = {c.id: c for c in char_rows}

    issues: list[ChapterQualityIssue] = []
    synthesized_count = 0

    for idx, seg in enumerate(segs):
        line_num = idx + 1
        active_take = takes_by_seg.get(seg.id)
        has_audio = bool(
            seg.audio_url
            or (active_take and (active_take.audio_url or active_take.audio_storage_key))
        )
        if has_audio:
            synthesized_count += 1
        else:
            issues.append(
                ChapterQualityIssue(
                    id=f"missing-{seg.id}",
                    category="missing_audio",
                    severity="error",
                    segment_id=seg.id,
                    line_number=line_num,
                    title=f"Line {line_num}: Missing audio take",
                    detail="No synthesized take found. Run Missing & Stale generation to fill this line.",
                )
            )

        # Check duration outlier (words-per-second sanity) for multi-word lines
        words = _normalize_words(seg.text)
        dur_ms = (
            active_take.duration_ms if active_take and active_take.duration_ms else None
        ) or seg.duration_ms
        if has_audio and dur_ms and dur_ms > 0 and len(words) >= 5:
            wps = len(words) / (dur_ms / 1000.0)
            if wps > 4.8:
                issues.append(
                    ChapterQualityIssue(
                        id=f"short-{seg.id}",
                        category="duration_outlier",
                        severity="warning",
                        segment_id=seg.id,
                        line_number=line_num,
                        title=f"Line {line_num}: Suspiciously short take ({wps:.1f} words/sec)",
                        detail=f"{len(words)} words in {dur_ms / 1000:.2f}s — may have truncated ending or skipped words.",
                    )
                )
            elif wps < 1.1:
                issues.append(
                    ChapterQualityIssue(
                        id=f"long-{seg.id}",
                        category="duration_outlier",
                        severity="warning",
                        segment_id=seg.id,
                        line_number=line_num,
                        title=f"Line {line_num}: Suspiciously long take ({wps:.1f} words/sec)",
                        detail=f"{len(words)} words took {dur_ms / 1000:.2f}s — check for runaway repetition or long dead silence.",
                    )
                )

        # Voice attribution consistency on dialogue
        if seg.is_dialogue:
            speaker_clean = (seg.speaker or "").strip().lower()
            if not speaker_clean or speaker_clean == "unknown":
                issues.append(
                    ChapterQualityIssue(
                        id=f"speaker-{seg.id}",
                        category="voice_attribution",
                        severity="warning",
                        segment_id=seg.id,
                        line_number=line_num,
                        title=f"Line {line_num}: Unattributed dialogue speaker",
                        detail="Dialogue line has no named speaker and may fall back to the default narrator voice.",
                    )
                )
            elif seg.character_id and seg.character_id in char_by_id:
                ch_obj = char_by_id[seg.character_id]
                if not ch_obj.assigned_voice_id:
                    issues.append(
                        ChapterQualityIssue(
                            id=f"uncast-{seg.id}",
                            category="voice_attribution",
                            severity="info",
                            segment_id=seg.id,
                            line_number=line_num,
                            title=f"Line {line_num}: Character '{ch_obj.name}' has no assigned voice",
                            detail="Assign a voice in Cast & Voices for consistent character timbre.",
                        )
                    )

        # Unresolved Foley cues
        for cue_i, cue in enumerate(seg.sfx_cues or []):
            if isinstance(cue, dict) and not cue.get("sfx_id"):
                issues.append(
                    ChapterQualityIssue(
                        id=f"foley-{seg.id}-{cue_i}",
                        category="foley_unresolved",
                        severity="warning",
                        segment_id=seg.id,
                        line_number=line_num,
                        title=f"Line {line_num}: Unresolved Foley cue",
                        detail=f"Cue '{cue.get('sfx_name') or cue.get('target_text') or 'SFX'}' is not linked to an SFX asset.",
                    )
                )

    # Master mix freshness check
    if synthesized_count > 0 and not chapter.audio_url:
        issues.append(
            ChapterQualityIssue(
                id=f"master-missing-{chapter.id}",
                category="master_sync",
                severity="warning",
                segment_id=None,
                line_number=None,
                title="Chapter master WAV not assembled",
                detail="Click Rebuild Master (CPU) in the Studio top bar to stitch all active takes.",
            )
        )
    elif synthesized_count > 0 and not chapter.mix_signature_sha256:
        issues.append(
            ChapterQualityIssue(
                id=f"master-stale-{chapter.id}",
                category="master_sync",
                severity="info",
                segment_id=None,
                line_number=None,
                title="Chapter master mix needs CPU rebuild",
                detail="Recent pause or waveform edits have not been baked into the chapter master WAV yet.",
            )
        )

    errors = sum(1 for i in issues if i.severity == "error")
    warnings = sum(1 for i in issues if i.severity == "warning")
    infos = sum(1 for i in issues if i.severity == "info")

    # Deterministic 0-100 health score
    penalty = min(100, errors * 12 + warnings * 4 + infos * 1)
    score = max(0, 100 - penalty)

    return ChapterQualityReport(
        chapter_id=chapter.id,
        chapter_number=chapter.chapter_number,
        chapter_title=chapter.title,
        score=score,
        total_segments=len(segs),
        synthesized_segments=synthesized_count,
        error_count=errors,
        warning_count=warnings,
        info_count=infos,
        issues=issues,
    )


# --- 8C: Opt-In Voice Reference Cleaning DSP (with Original vs Cleaned A/B metrics) ---


def clean_voice_reference_wav_bytes(
    wav_bytes: bytes,
    target_rms_dbfs: float = -18.0,
    peak_ceiling_dbfs: float = -1.5,
    filename: str | None = None,
) -> tuple[bytes, dict[str, Any]]:
    """Clean a voice cloning reference clip (WAV fast-path or M4A/MP3/OGG/OPUS via ffmpeg fallback):
    80 Hz high-pass rumble removal, gentle noise floor attenuation, and ACX-safe RMS/peak
    normalization. Returns `(cleaned_wav_bytes, metrics)`.
    """
    from app.core.audio_io import decode_audio_to_pcm16_wav

    decoded = decode_audio_to_pcm16_wav(
        wav_bytes,
        filename=filename,
        target_sr=None,
        mono=True,
    )
    with wave.open(io.BytesIO(decoded.wav_bytes), "rb") as wf:
        sr = wf.getframerate()
        ch = wf.getnchannels()
        sw = wf.getsampwidth()
        frames = wf.readframes(wf.getnframes())

    if sw != 2 or sr <= 0:
        raise ValueError("Voice reference cleaning requires a 16-bit PCM WAV file.")

    pcm = array("h")
    pcm.frombytes(frames)
    if ch > 1:
        pcm = array("h", (pcm[i] for i in range(0, len(pcm), ch)))

    before = analyze_pcm16_quality(pcm, sr)
    f32 = pcm16_to_float32(pcm)

    # 1. First-order 80 Hz high-pass filter to strip mic rumble / AC hum
    rc = 1.0 / (2.0 * math.pi * 80.0)
    dt = 1.0 / float(sr)
    alpha = rc / (rc + dt)
    hp = array("f", [0.0]) * len(f32)
    prev_x = 0.0
    prev_y = 0.0
    for i, x in enumerate(f32):
        y = alpha * (prev_y + x - prev_x)
        hp[i] = y
        prev_x = x
        prev_y = y

    # 2. Gentle soft noise gate below -45 dBFS (attenuates background hiss by 12 dB without hard chopping)
    gate_thresh = 10.0 ** (-45.0 / 20.0)
    for i, y in enumerate(hp):
        if abs(y) < gate_thresh:
            hp[i] = y * 0.25

    # 3. RMS normalize toward target_rms_dbfs, capped by peak_ceiling_dbfs
    sum_sq = sum(v * v for v in hp)
    rms = math.sqrt(sum_sq / max(1, len(hp)))
    peak = max((abs(v) for v in hp), default=0.0)
    target_rms = 10.0 ** (target_rms_dbfs / 20.0)
    peak_ceil = 10.0 ** (peak_ceiling_dbfs / 20.0)

    gain = (target_rms / rms) if rms > 1e-6 else 1.0
    if peak * gain > peak_ceil and peak > 1e-6:
        gain = peak_ceil / peak
    gain = max(0.1, min(8.0, gain))

    for i in range(len(hp)):
        v = hp[i] * gain
        hp[i] = -peak_ceil if v < -peak_ceil else (peak_ceil if v > peak_ceil else v)

    out_pcm = float32_to_pcm16(hp)
    after = analyze_pcm16_quality(out_pcm, sr)

    out_buf = io.BytesIO()
    with wave.open(out_buf, "wb") as wf_out:
        wf_out.setnchannels(1)
        wf_out.setsampwidth(2)
        wf_out.setframerate(sr)
        wf_out.writeframes(out_pcm.tobytes())

    return out_buf.getvalue(), {
        "before": before.to_dict(),
        "after": after.to_dict(),
        "applied_gain_db": round(20.0 * math.log10(max(1e-6, gain)), 2),
    }


# --- 8E: Word-Level Forced Alignment, Spoken-Tag Leak & Hallucination Scoring ---

_PARALINGUISTIC_TAG_RE = re.compile(r"\[([a-zA-Z_ -]{2,24})\]")


def detect_spoken_tag_leaks(expected_text: str, asr_transcript: str) -> list[str]:
    """Detect if bracketed paralinguistic cues like `[sigh]` or `[laugh]` were literally spoken.

    Compares bracketed tag tokens present in `expected_text` (excluding words that also appear
    in normal prose outside brackets) against the ASR hypothesis.
    """
    raw_tags = _PARALINGUISTIC_TAG_RE.findall(expected_text or "")
    if not raw_tags:
        return []

    prose_words = set(_normalize_words(expected_text))
    hyp_words = set(_normalize_words(asr_transcript))
    leaks: list[str] = []

    for raw in raw_tags:
        tokens = _WORD_RE.findall(raw.replace("_", " ").lower())
        if not tokens:
            continue
        # Only flag if the tag word wasn't legitimately in the prose text too
        if all(t in hyp_words for t in tokens) and any(t not in prose_words for t in tokens):
            leaks.append(raw.strip().lower())

    return sorted(set(leaks))


def align_and_score_segments(
    segments: list[dict[str, Any]],
    asr_words: list[dict[str, Any]],
    *,
    spoken_tag_check: bool = True,
) -> dict[str, Any]:
    """Map word-level ASR timestamps onto script segments and score WER, tag leaks, and anomalies.

    Each item in `segments` expects:
      `{"id": str, "order_index": int, "text": str, "start_ms": int | None, "end_ms": int | None}`
    Each item in `asr_words` expects:
      `{"word": str, "start": float, "end": float}` (seconds) or `start_ms` / `end_ms`.
    """
    norm_words: list[dict[str, Any]] = []
    for w in asr_words:
        token = str(w.get("word") or w.get("text") or "").strip()
        if not token:
            continue
        if "start_ms" in w and "end_ms" in w:
            s_ms = int(round(float(w["start_ms"])))
            e_ms = int(round(float(w["end_ms"])))
        else:
            s_ms = int(round(float(w.get("start", 0.0)) * 1000.0))
            e_ms = int(round(float(w.get("end", 0.0)) * 1000.0))
        norm_words.append({"word": token, "start_ms": max(0, s_ms), "end_ms": max(s_ms, e_ms)})

    has_seg_bounds = any(
        (s.get("end_ms") or 0) > (s.get("start_ms") or 0) for s in segments
    )

    segment_reports: list[dict[str, Any]] = []
    flagged_segment_ids: list[str] = []
    total_exp_words = 0
    total_wer_weighted = 0.0
    total_leaked_tags = 0

    word_cursor = 0
    total_expected_all = sum(max(1, len(_normalize_words(s.get("text", "")))) for s in segments)

    for seg in segments:
        seg_id = str(seg.get("id") or "")
        order_idx = int(seg.get("order_index", 0))
        expected_text = str(seg.get("text") or "")
        s_ms = seg.get("start_ms")
        e_ms = seg.get("end_ms")

        if has_seg_bounds and s_ms is not None and e_ms is not None and e_ms > s_ms:
            # Match words whose midpoint falls inside [s_ms - 80ms, e_ms + 80ms]
            seg_words = [
                w
                for w in norm_words
                if (s_ms - 80) <= ((w["start_ms"] + w["end_ms"]) // 2) <= (e_ms + 80)
            ]
        else:
            # Monotonic proportional slice when segment time bounds aren't provided
            exp_len = max(1, len(_normalize_words(expected_text)))
            share = int(round(len(norm_words) * (exp_len / max(1, total_expected_all))))
            seg_words = norm_words[word_cursor : word_cursor + max(1, share)]
            word_cursor += len(seg_words)

        hyp_text = " ".join(w["word"] for w in seg_words)
        diff = diff_expected_vs_transcript(expected_text, hyp_text)
        leaked_tags = (
            detect_spoken_tag_leaks(expected_text, hyp_text) if spoken_tag_check else []
        )

        # Duration anomaly check (normal audiobook speech ~1.5 - 5.0 words/sec)
        duration_anomaly: str | None = None
        if s_ms is not None and e_ms is not None and e_ms > s_ms and diff.expected_word_count >= 4:
            dur_sec = (e_ms - s_ms) / 1000.0
            wps = diff.expected_word_count / max(0.1, dur_sec)
            if wps > 7.5:
                duration_anomaly = f"Too fast ({wps:.1f} words/s) — possible skipped audio"
            elif wps < 0.6:
                duration_anomaly = f"Too slow ({wps:.1f} words/s) — possible TTS babble/silence loop"

        severity = diff.severity
        if leaked_tags or duration_anomaly:
            severity = "error"

        if severity in ("warning", "error"):
            flagged_segment_ids.append(seg_id)

        total_exp_words += diff.expected_word_count
        total_wer_weighted += diff.wer * diff.expected_word_count
        total_leaked_tags += len(leaked_tags)

        segment_reports.append(
            {
                "segment_id": seg_id,
                "order_index": order_idx,
                "expected_text": expected_text,
                "asr_transcript": hyp_text,
                "wer": diff.wer,
                "severity": severity,
                "missing_words": diff.missing_words,
                "hallucinated_words": diff.hallucinated_words,
                "leaked_tags": leaked_tags,
                "duration_anomaly": duration_anomaly,
                "summary": diff.summary,
                "words": seg_words,
            }
        )

    overall_wer = round(total_wer_weighted / max(1, total_exp_words), 4)
    return {
        "overall_wer": overall_wer,
        "total_segments": len(segments),
        "flagged_count": len(flagged_segment_ids),
        "flagged_segment_ids": flagged_segment_ids,
        "total_leaked_tags": total_leaked_tags,
        "passed": len(flagged_segment_ids) == 0 and total_leaked_tags == 0,
        "segments": segment_reports,
    }
