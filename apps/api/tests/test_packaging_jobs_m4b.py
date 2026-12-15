"""Tests for Phase 4: Resumable Async Multi-Volume Packaging (MP3 ZIP & Chaptered M4B)."""

import math
import shutil
import wave
from array import array
from pathlib import Path

import pytest
from app.services.audio_packaging import AudioPackagingService
from app.services.packaging_jobs import (
    _run_subprocess,
    build_ffmetadata_content,
    compute_volume_content_hash,
    escape_ffmetadata,
    partition_chapters_by_count,
    partition_chapters_by_max_duration,
    probe_audio_duration_ms,
    verify_m4b_chapters_ffprobe,
)


def _write_test_wav(
    path: Path, duration_sec: float, freq_hz: float = 330.0, sr: int = 24000
) -> None:
    n = int(round(duration_sec * sr))
    two_pi_f = 2.0 * math.pi * freq_hz / float(sr)
    pcm = array("h", (int(math.sin(two_pi_f * i) * 0.4 * 32767.0) for i in range(n)))
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


def test_partition_chapters_by_max_duration_closest_without_going_over():
    """35 chapters = 9h 46m, ch 36 = +17m (10h 03m > 10h) -> Vol 1 closes at 35 chapters."""
    target_ms = 10 * 60 * 60 * 1000  # 10 hours
    # 34 chapters of 16m44s + 1 chapter of 17m04s = 586m = 9h 46m exactly
    chapters = [(f"ch_{i}", 16 * 60 * 1000 + 44 * 1000) for i in range(1, 35)]
    chapters.append(("ch_35", 17 * 60 * 1000 + 4 * 1000))
    # Chapter 36 is 17 minutes -> would push to 10h 03m
    chapters.append(("ch_36", 17 * 60 * 1000))
    chapters.append(("ch_37", 15 * 60 * 1000))

    vols = partition_chapters_by_max_duration(chapters, target_ms)
    assert len(vols) == 2
    assert len(vols[0][0]) == 35
    assert vols[0][1] is False
    assert sum(d for _, d in vols[0][0]) == 586 * 60 * 1000
    assert [c for c, _ in vols[1][0]] == ["ch_36", "ch_37"]
    assert vols[1][1] is False


def test_partition_single_oversized_chapter_flagged():
    target_ms = 60 * 60 * 1000  # 1 hour
    chapters = [("ch_1", 30 * 60 * 1000), ("ch_huge", 75 * 60 * 1000), ("ch_3", 20 * 60 * 1000)]
    vols = partition_chapters_by_max_duration(chapters, target_ms)
    assert len(vols) == 3
    assert vols[1][0][0][0] == "ch_huge"
    assert vols[1][1] is True


def test_partition_chapters_by_count():
    chapters = [(f"ch_{i}", 60_000) for i in range(1, 1001)]
    vols = partition_chapters_by_count(chapters, 50)
    assert len(vols) == 20
    assert all(len(v[0]) == 50 for v in vols)


def test_volume_content_hash_invalidates_on_audio_or_metadata_change():
    base_chapters = [
        {
            "chapter_id": "c1",
            "chapter_number": 1,
            "chapter_title": "Awakening",
            "source_audio_hash": "aaa111",
        },
        {
            "chapter_id": "c2",
            "chapter_number": 2,
            "chapter_title": "The Vault",
            "source_audio_hash": "bbb222",
        },
    ]
    kwargs = dict(
        chapter_entries=base_chapters,
        project_title="Shadow of Alexandria",
        author="E. Vance",
        narrator="Novelova Full-Cast Audio",
        genre="Fantasy",
        year="2026",
        volume_index=1,
        total_volumes=2,
        output_format="m4b",
        aac_bitrate="96k",
        cover_sha256="cover123",
    )
    h_base = compute_volume_content_hash(**kwargs)

    # Replacing source audio MUST invalidate cache even with identical IDs/metadata
    mod_audio = [dict(base_chapters[0], source_audio_hash="aaa999"), base_chapters[1]]
    assert compute_volume_content_hash(**{**kwargs, "chapter_entries": mod_audio}) != h_base

    # Changing chapter title MUST invalidate cache
    mod_ch_title = [dict(base_chapters[0], chapter_title="Reawakening"), base_chapters[1]]
    assert compute_volume_content_hash(**{**kwargs, "chapter_entries": mod_ch_title}) != h_base

    # Changing project title, author, bitrate, or cover MUST invalidate cache
    assert compute_volume_content_hash(**{**kwargs, "project_title": "New Title"}) != h_base
    assert compute_volume_content_hash(**{**kwargs, "author": "Other Author"}) != h_base
    assert compute_volume_content_hash(**{**kwargs, "aac_bitrate": "128k"}) != h_base
    assert compute_volume_content_hash(**{**kwargs, "cover_sha256": "cover999"}) != h_base


def test_ffmetadata_escaping_and_structure():
    assert escape_ffmetadata("A=B; C#D\\E\nF") == r"A\=B\; C\#D\\E F"
    meta = build_ffmetadata_content(
        title="Book #1: Dawn = Light",
        author="A. Author",
        narrator="Full Cast",
        album="Book #1",
        genre="Audiobook",
        year="2026",
        volume_index=1,
        total_volumes=3,
        chapters=[
            {"title": "Chapter 1: Intro", "start_ms": 0, "end_ms": 1500},
            {"title": "Chapter 2: Next", "start_ms": 1500, "end_ms": 3500},
        ],
    )
    assert meta.startswith(";FFMETADATA1\n")
    assert "track=1/3" in meta
    assert "START=1500" in meta
    assert "END=3500" in meta


@pytest.mark.asyncio
async def test_ffmpeg_m4b_encoding_and_ffprobe_chapter_verification(tmp_path: Path):
    """End-to-end FFmpeg M4B mux + ffprobe per-chapter timestamp verification."""
    ffmpeg = AudioPackagingService._find_ffmpeg_binary()
    if not shutil.which(ffmpeg) and not Path(ffmpeg).is_file():
        pytest.skip("ffmpeg not installed in test environment")

    wav1 = tmp_path / "ch1.wav"
    wav2 = tmp_path / "ch2.wav"
    _write_test_wav(wav1, 1.5, freq_hz=260.0, sr=44100)
    _write_test_wav(wav2, 2.0, freq_hz=390.0, sr=44100)

    d1 = await probe_audio_duration_ms(wav1)
    d2 = await probe_audio_duration_ms(wav2)
    expected = [
        {"title": "Chapter 1: First", "start_ms": 0, "end_ms": d1},
        {"title": "Chapter 2: Second", "start_ms": d1, "end_ms": d1 + d2},
    ]

    concat_txt = tmp_path / "concat.txt"
    concat_txt.write_text(f"file '{wav1}'\nfile '{wav2}'\n", encoding="utf-8")
    meta_txt = tmp_path / "meta.txt"
    meta_txt.write_text(
        build_ffmetadata_content(
            title="Test Book",
            author="Tester",
            narrator="Novelova",
            album="Test Book",
            genre="Audiobook",
            year="2026",
            volume_index=1,
            total_volumes=1,
            chapters=expected,
        ),
        encoding="utf-8",
    )

    out_m4b = tmp_path / "test_book.m4b"
    rc, _out, err = await _run_subprocess(
        [
            ffmpeg,
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(concat_txt),
            "-i",
            str(meta_txt),
            "-map",
            "0:a",
            "-map_metadata",
            "1",
            "-map_chapters",
            "1",
            "-c:a",
            "aac",
            "-b:a",
            "96k",
            "-ar",
            "44100",
            "-ac",
            "1",
            "-movflags",
            "+faststart",
            str(out_m4b),
        ]
    )
    assert rc == 0, f"FFmpeg failed: {err.decode(errors='ignore')}"
    assert out_m4b.is_file() and out_m4b.stat().st_size > 1024

    report = await verify_m4b_chapters_ffprobe(out_m4b, expected)
    assert report["verified"] is True, f"Verification errors: {report['errors']}"
    assert report["probed_chapter_count"] == 2
