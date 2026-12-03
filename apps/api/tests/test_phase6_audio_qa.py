"""Phase 6 tests: 5-step ASR text diff, acoustic PCM analyzer, Chapter Quality Report, and Voice Cleaner."""

from __future__ import annotations

import io
import math
import uuid
import wave
from array import array

import pytest
from app.db.session import get_session_factory, init_db
from app.models.chapter import ChapterModel, ScriptSegmentModel
from app.models.project import ProjectModel
from app.models.user import UserModel
from app.services.audio_qa import (
    MASTERING_POLICY,
    analyze_pcm16_quality,
    clean_voice_reference_wav_bytes,
    diff_expected_vs_transcript,
    generate_chapter_quality_report,
)
from app.services.stem_reconstruction import float32_to_pcm16
from sqlalchemy import delete, select


def _make_wav(samples_f32: array, sr: int = 24000) -> bytes:
    pcm = float32_to_pcm16(samples_f32)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    return buf.getvalue()


def test_asr_text_diff_flags_missing_and_hallucinated_words():
    ok = diff_expected_vs_transcript(
        "Hold the breach! [shouting] None of us will see dawn.",
        "Hold the breach none of us will see dawn",
    )
    assert ok.severity == "ok"
    assert ok.wer == 0.0

    bad = diff_expected_vs_transcript(
        "Beneath the shattered citadel the ash choked wind carried the distant hum of an awakening core.",
        "Beneath the shattered citadel banana pineapple extra words.",
    )
    assert bad.severity == "error"
    assert bad.wer >= 0.25
    assert len(bad.missing_words) >= 4
    assert "banana" in bad.hallucinated_words


def test_pcm16_analyzer_detects_clipping_and_long_internal_silence():
    sr = 24000
    # 0.5s full-scale clipped tone + 1.8s silence + 0.5s tone
    clipped = array("h", [32767 if i % 2 == 0 else -32767 for i in range(sr // 2)])
    silence = array("h", [0] * int(sr * 1.8))
    tail = array("h", [8000 if i % 2 == 0 else -8000 for i in range(sr // 2)])
    buf = array("h", clipped)
    buf.extend(silence)
    buf.extend(tail)

    m = analyze_pcm16_quality(buf, sr)
    assert m.is_clipping is True
    assert m.clipped_samples >= 100
    assert m.has_long_silence is True
    assert m.longest_internal_silence_ms >= 1500


def test_voice_reference_cleaner_improves_quiet_rumble_wav():
    sr = 24000
    n = sr  # 1s
    # Quiet speech-band 300 Hz sine + 30 Hz rumble
    raw = array(
        "f",
        (
            0.03 * math.sin(2.0 * math.pi * 300.0 * i / sr)
            + 0.02 * math.sin(2.0 * math.pi * 30.0 * i / sr)
            for i in range(n)
        ),
    )
    cleaned_bytes, metrics = clean_voice_reference_wav_bytes(_make_wav(raw, sr))
    assert cleaned_bytes[:4] == b"RIFF"
    # Cleaned RMS should be raised closer to -18 dBFS and peak kept below -1.0 dBFS
    assert metrics["after"]["rms_dbfs"] > metrics["before"]["rms_dbfs"]
    assert metrics["after"]["peak_dbfs"] <= -1.0
    assert MASTERING_POLICY["neural_sr_default_enabled"] is False


@pytest.mark.asyncio
async def test_automated_chapter_quality_report_catches_issues():
    await init_db()
    proj_id = str(uuid.uuid4())
    chap_id = str(uuid.uuid4())

    async with get_session_factory()() as db:
        owner = (await db.execute(select(UserModel).limit(1))).scalar_one()
        proj = ProjectModel(id=proj_id, title="QA Report Project", user_id=owner.id)
        chap = ChapterModel(id=chap_id, project_id=proj_id, chapter_number=1, title="QA Chapter")
        segs = [
            # Line 1: healthy synthesized line
            ScriptSegmentModel(
                id=str(uuid.uuid4()),
                chapter_id=chap_id,
                order_index=0,
                text="The morning sun rose quietly over the valley.",
                speaker="Narrator",
                audio_url="projects/p/audio/takes/s1.wav",
                duration_ms=2800,
                audio_status="complete",
            ),
            # Line 2: missing audio + unattributed dialogue
            ScriptSegmentModel(
                id=str(uuid.uuid4()),
                chapter_id=chap_id,
                order_index=1,
                text="Who is there in the shadows?",
                speaker="Unknown",
                is_dialogue=True,
                audio_url=None,
                audio_status="pending",
            ),
            # Line 3: suspiciously short take (10 words in 0.8s = 12.5 wps!)
            ScriptSegmentModel(
                id=str(uuid.uuid4()),
                chapter_id=chap_id,
                order_index=2,
                text="One two three four five six seven eight nine ten words here.",
                speaker="Narrator",
                audio_url="projects/p/audio/takes/s3.wav",
                duration_ms=800,
                audio_status="complete",
            ),
        ]
        db.add_all([proj, chap, *segs])
        await db.commit()

        try:
            report = await generate_chapter_quality_report(proj_id, chap_id, db)
            assert report.total_segments == 3
            assert report.synthesized_segments == 2
            assert report.score < 100
            categories = {i.category for i in report.issues}
            assert "missing_audio" in categories
            assert "duration_outlier" in categories
            assert "voice_attribution" in categories
        finally:
            await db.execute(delete(ProjectModel).where(ProjectModel.id == proj_id))
            await db.commit()
