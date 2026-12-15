"""Speech to Text Studio tests: 4 T4 ASR adapters, exporters (.txt/.srt/.vtt),
DB persistence across reload, speaker renaming, inline editing, and LLM polish."""

from __future__ import annotations

import ast
import io
import wave

import pytest
from app.db.session import get_session_factory, init_db
from app.models.transcription_job import TranscriptionJobModel
from app.models.user import UserModel
from app.services.speech_to_text import (
    SpeechToTextService,
    format_transcript_srt,
    format_transcript_txt,
    format_transcript_vtt,
)
from app.services.stt_models import get_stt_adapter, list_stt_models
from novelova_core.exceptions import ValidationError
from sqlalchemy import delete, select


def _make_sample_wav(duration_sec: float = 2.0, sr: int = 16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(b"\x00\x00" * int(sr * duration_sec))
    return buf.getvalue()


def test_all_4_stt_adapters_and_valid_colab_scripts():
    models = list_stt_models()
    ids = [m["id"] for m in models]
    assert ids == [
        "whisper-large-v3-turbo",
        "parakeet-tdt-0.6b-v3",
        "qwen3-asr-1.7b",
        "whisperx-large-v3",
    ]

    for model_id in ids:
        adapter = get_stt_adapter(model_id)
        src = adapter.build_colab_script(
            job_id=f"stt_{model_id[:8]}",
            source_storage_key=f"stt/u1/stt_{model_id[:8]}/source.mp3",
            language="en",
            diarize=adapter.info.supports_diarization,
            word_timestamps=True,
            r2_endpoint="http://localhost:9000",
            r2_bucket="novelova",
            r2_access_key="ak",
            r2_secret_key="sk",
            hf_token="hf_test_token" if adapter.info.requires_hf_token else None,
        )
        ast.parse(src)
        assert adapter.info.hf_repo in src
        assert "ffmpeg" in src
        assert "--no-deps" in src

    with pytest.raises(ValidationError):
        get_stt_adapter("nonexistent-asr-model")


def test_transcript_exporters_txt_srt_vtt():
    segments = [
        {
            "id": "seg_0",
            "speaker": "SPEAKER_00",
            "start": 0.0,
            "end": 3.25,
            "text": "Welcome to the studio.",
            "words": [],
        },
        {
            "id": "seg_1",
            "speaker": "SPEAKER_01",
            "start": 3.5,
            "end": 6.75,
            "text": "Glad to be here.",
            "words": [],
        },
    ]
    speaker_names = {"SPEAKER_00": "Host"}

    txt = format_transcript_txt(
        segments, speaker_names, include_speakers=True, include_timestamps=True
    )
    assert "[00:00] Host: Welcome to the studio." in txt
    assert "[00:04] Speaker 2: Glad to be here." in txt

    srt = format_transcript_srt(segments, speaker_names, include_speakers=True)
    assert "1\n00:00:00,000 --> 00:00:03,250\nHost: Welcome to the studio." in srt
    assert "2\n00:00:03,500 --> 00:00:06,750\nSpeaker 2: Glad to be here." in srt

    vtt = format_transcript_vtt(segments, speaker_names, include_speakers=True)
    assert vtt.startswith("WEBVTT\n\n")
    assert "00:00:00.000 --> 00:00:03.250\n<v Host>Welcome to the studio." in vtt


@pytest.mark.asyncio
async def test_stt_db_persistence_editing_speaker_rename_and_polish():
    await init_db()
    created_job_ids: list[str] = []

    async with get_session_factory()() as db:
        user = (await db.execute(select(UserModel).limit(1))).scalar_one()
        wav_bytes = _make_sample_wav(2.0)

        try:
            # Reject unsupported extension
            with pytest.raises(ValidationError):
                await SpeechToTextService.start_job(
                    user=user,
                    filename="notes.pdf",
                    raw_bytes=b"not audio",
                    model_id="whisper-large-v3-turbo",
                    language=None,
                    diarize=True,
                    word_timestamps=True,
                    title=None,
                    colab_account_id=None,
                    allow_dev_offline=True,
                    db=db,
                )

            # Start offline preview transcription job
            job = await SpeechToTextService.start_job(
                user=user,
                filename="chapter_01_interview.wav",
                raw_bytes=wav_bytes,
                model_id="whisper-large-v3-turbo",
                language="en",
                diarize=True,
                word_timestamps=True,
                title=None,
                colab_account_id=None,
                allow_dev_offline=True,
                db=db,
            )
            job_id = job["job_id"]
            created_job_ids.append(job_id)

            assert job["status"] == "complete"
            assert job["title"] == "chapter 01 interview"
            assert job["segment_count"] == 3
            assert job["speaker_count"] == 2
            assert len(job["segments"][0]["words"]) > 0

            # Reload from DB via list_jobs & get_job
            listed = await SpeechToTextService.list_jobs(user.id, db, limit=10)
            assert any(j["job_id"] == job_id for j in listed)

            fetched = await SpeechToTextService.get_job(job_id, user.id, db)
            assert fetched["job_id"] == job_id

            # Rename title, rename speaker, and edit first segment
            edited_segs = list(fetched["segments"])
            edited_segs[0] = {**edited_segs[0], "text": "hello world from edited take"}
            updated = await SpeechToTextService.update_job(
                job_id=job_id,
                user_id=user.id,
                title="Chapter 1 Director Commentary",
                speaker_names={"SPEAKER_00": "Director", "SPEAKER_01": "Narrator"},
                segments=edited_segs,
                db=db,
            )
            assert updated["title"] == "Chapter 1 Director Commentary"
            assert updated["speaker_names"]["SPEAKER_00"] == "Director"
            assert updated["segments"][0]["text"] == "hello world from edited take"
            assert len(updated["segments"][0]["words"]) == 5

            # Polish transcript (LLM or deterministic fallback)
            polished = await SpeechToTextService.polish_job(job_id, user.id, db)
            assert polished["segments"][0]["text"][0].isupper()

            # Stream audio bytes
            audio_data, media_type = await SpeechToTextService.get_audio_bytes(job_id, user.id, db)
            assert media_type == "audio/wav"
            assert len(audio_data) == len(wav_bytes)

            # Delete job
            await SpeechToTextService.delete_job(job_id, user.id, db)
            created_job_ids.remove(job_id)
        finally:
            if created_job_ids:
                await db.execute(
                    delete(TranscriptionJobModel).where(
                        TranscriptionJobModel.id.in_(created_job_ids)
                    )
                )
                await db.commit()
