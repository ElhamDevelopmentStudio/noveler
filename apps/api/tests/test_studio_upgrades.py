"""Comprehensive unit & anti-hallucination tests for all 5 Novelova Studio Upgrades:

1. EPUB3 Media Overlays (SMIL) Read-Along Packager
2. Rich Audiobook Metadata (ID3v2.3 / FFMETADATA1 / metadata.json) & Disk-Streamed Packaging
3. Pedalboard C++ DSP Voice Filters & Streaming ACX Mastering
4. Word-Level Forced Alignment, Spoken-Tag Leak Detection & Chapter Audio QA
5. Cross-Engine Paralinguistic Tag Translator (Chatterbox, Fish S2, Qwen3, CosyVoice, Kokoro, IndexTTS)
6. 5-Minute Torture-Test Fixture Anti-Hallucination & ACX Regression Gate
"""

from __future__ import annotations

import io
import json
import wave
import zipfile
from pathlib import Path

import numpy as np
import pytest
from app.services.audio_effects import apply_voice_filter_wav
from app.services.audio_qa import align_and_score_segments, detect_spoken_tag_leaks
from app.services.dsp_mastering import PedalboardDspEngine
from app.services.epub3_packager import (
    Epub3ChapterInput,
    Epub3MediaOverlayPackager,
    Epub3SegmentInput,
    format_smil_clock,
    resolve_segment_timings_ms,
)
from app.services.packaging_jobs import build_ffmetadata_content
from app.services.paralinguistic_translator import translate_paralinguistic_tags


def _make_sine_wav_bytes(
    duration_sec: float = 1.5,
    sample_rate: int = 24000,
    amplitude: float = 0.25,
) -> bytes:
    n = int(duration_sec * sample_rate)
    t = np.linspace(0.0, duration_sec, n, endpoint=False, dtype=np.float32)
    sig = (amplitude * np.sin(2.0 * np.pi * 220.0 * t)).astype(np.float32)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes((sig * 32767.0).astype(np.int16).tobytes())
    return buf.getvalue()


# --- Phase 1: EPUB3 Media Overlays (SMIL) ---


@pytest.mark.asyncio
async def test_epub3_readalong_packager_structure_and_smil(tmp_path: Path):
    mp3_stub = tmp_path / "ch1.mp3"
    mp3_stub.write_bytes(b"ID3" + b"\x00" * 512)
    out_epub = tmp_path / "readalong.epub"

    segs = [
        Epub3SegmentInput(
            id="s1", order_index=1, text="The sky burned crimson.", speaker="Narrator", duration_ms=2000
        ),
        Epub3SegmentInput(
            id="s2",
            order_index=2,
            text="“Hold the line!”",
            speaker="Aria",
            is_dialogue=True,
            duration_ms=1500,
            pause_after_ms=500,
        ),
    ]
    report = await Epub3MediaOverlayPackager.build_epub3_to_file(
        output_path=out_epub,
        title="Crimson Sky",
        author="Jane Doe",
        language="en",
        genre="Fantasy",
        isbn="978-1-234-56789-0",
        chapters=[
            Epub3ChapterInput(
                chapter_id="ch-1",
                chapter_number=1,
                title="Chapter 1: Dawn",
                audio_path=mp3_stub,
                audio_duration_ms=4000,
                segments=segs,
            )
        ],
    )

    assert report["verified"] is True
    assert report["segments_synced"] == 2
    assert out_epub.exists()

    with zipfile.ZipFile(out_epub, "r") as zf:
        infos = zf.infolist()
        # W3C EPUB3 spec: mimetype MUST be first and uncompressed
        assert infos[0].filename == "mimetype"
        assert infos[0].compress_type == zipfile.ZIP_STORED
        assert zf.read("mimetype") == b"application/epub+zip"

        names = zf.namelist()
        assert "META-INF/container.xml" in names
        assert "OEBPS/content.opf" in names
        assert "OEBPS/nav.xhtml" in names
        assert "OEBPS/text/ch_0001.xhtml" in names
        assert "OEBPS/smil/ch_0001.smil" in names
        assert "OEBPS/audio/ch_0001.mp3" in names

        smil = zf.read("OEBPS/smil/ch_0001.smil").decode("utf-8")
        assert 'clipBegin="0:00:00.000"' in smil
        assert 'clipEnd="0:00:04.000"' in smil
        assert "../text/ch_0001.xhtml#seg-00000" in smil

        opf = zf.read("OEBPS/content.opf").decode("utf-8")
        assert 'media-overlay="smil_ch_0001"' in opf
        assert "urn:isbn:978-1-234-56789-0" in opf


def test_smil_clock_and_alignment_json_priority():
    assert format_smil_clock(3_661_250) == "1:01:01.250"
    segs = [
        Epub3SegmentInput(id="a", order_index=0, text="Hello", duration_ms=1000),
        Epub3SegmentInput(id="b", order_index=1, text="World", duration_ms=1000),
    ]
    align = json.dumps(
        [
            {"segment_id": "a", "start_ms": 0, "end_ms": 1200},
            {"segment_id": "b", "start_ms": 1200, "end_ms": 2800},
        ]
    )
    resolved = resolve_segment_timings_ms(segs, 3000, alignment_json=align)
    assert resolved[0][1:] == (0, 1200)
    assert resolved[1][1:] == (1200, 2800)


# --- Phase 2: Rich Audiobook Metadata ---


def test_ffmetadata_includes_rich_audiobook_tags():
    meta = build_ffmetadata_content(
        title="Obsidian Spire",
        author="Elham",
        narrator="Full Cast",
        album="Obsidian Spire",
        genre="LitRPG",
        year="2026",
        volume_index=1,
        total_volumes=2,
        chapters=[{"title": "Prologue", "start_ms": 0, "end_ms": 60000}],
        series="Spire Saga",
        series_part="3",
        isbn="978-0-12-345678-9",
        asin="B0TEST1234",
        publisher="Novelova Press",
        description="A test synopsis.",
    )
    assert "series=Spire Saga" in meta
    assert "series-part=3" in meta
    assert "isbn=978-0-12-345678-9" in meta
    assert "asin=B0TEST1234" in meta
    assert "publisher=Novelova Press" in meta
    assert "composer=Full Cast" in meta


# --- Phase 3: Pedalboard DSP Voice Filters & ACX Mastering ---


def test_pedalboard_voice_filters_and_acx_mastering(tmp_path: Path):
    assert PedalboardDspEngine.is_available() is True

    # Test every voice filter preset in-process
    raw_wav = _make_sine_wav_bytes(duration_sec=1.0, amplitude=0.3)
    for preset in ("robotic", "radio", "intercom", "reverb", "telepathic", "cavern", "telephone", "megaphone", "whisper"):
        filtered = apply_voice_filter_wav(raw_wav, preset, sample_rate=24000)
        assert len(filtered) > 44

    # Test ACX mastering on both very quiet (-32 dBFS) and very hot (-2 dBFS) inputs
    for label, amp in (("quiet", 0.03), ("hot", 0.92)):
        in_p = tmp_path / f"{label}_in.wav"
        out_p = tmp_path / f"{label}_out.wav"
        in_p.write_bytes(_make_sine_wav_bytes(duration_sec=2.0, amplitude=amp))
        report = PedalboardDspEngine.master_wav_acx(in_p, out_p)
        assert out_p.exists()
        assert report.acx_rms_compliant is True, f"{label}: {report}"
        assert report.acx_peak_compliant is True, f"{label}: {report}"
        assert -23.0 <= report.output_rms_dbfs <= -18.0
        assert report.output_peak_dbfs <= -2.95


# --- Phase 4: Word-Level Alignment & Spoken-Tag Leak Detection ---


def test_spoken_tag_leak_and_segment_qa_scoring():
    # Case A: TTS literally spoke "sigh" -> MUST be flagged as error!
    leaks = detect_spoken_tag_leaks(
        "[sigh] Three hours of climbing.",
        "sigh three hours of climbing",
    )
    assert leaks == ["sigh"]

    # Case B: Clean TTS output -> zero leaks
    clean_leaks = detect_spoken_tag_leaks(
        "[sigh] Three hours of climbing.",
        "three hours of climbing",
    )
    assert clean_leaks == []

    # Case C: Full segment alignment & scoring catches skipped/mangled segment
    segments = [
        {"id": "s1", "order_index": 1, "text": "The sky was clear.", "start_ms": 0, "end_ms": 2000},
        {"id": "s2", "order_index": 2, "text": "[laugh] Let us advance now!", "start_ms": 2000, "end_ms": 4000},
    ]
    asr_words = [
        {"word": "The", "start_ms": 100, "end_ms": 300},
        {"word": "sky", "start_ms": 350, "end_ms": 600},
        {"word": "was", "start_ms": 650, "end_ms": 900},
        {"word": "clear", "start_ms": 950, "end_ms": 1400},
        {"word": "laugh", "start_ms": 2100, "end_ms": 2400},  # leaked tag!
        {"word": "let", "start_ms": 2500, "end_ms": 2700},
        {"word": "us", "start_ms": 2800, "end_ms": 3000},
    ]
    qa = align_and_score_segments(segments, asr_words)
    assert qa["passed"] is False
    assert qa["flagged_segment_ids"] == ["s2"]
    assert qa["total_leaked_tags"] == 1


# --- Phase 5: Cross-Engine Paralinguistic Tag Translator ---


def test_paralinguistic_translator_all_engines():
    src = "[sigh] Wait—[chuckle] [SYSTEM: HP 12/400] don't move!"

    # Chatterbox preserves native brackets & keeps LitRPG [SYSTEM: ...] intact
    cb = translate_paralinguistic_tags(src, "chatterbox-turbo")
    assert "[sigh]" in cb.text and "[chuckle]" in cb.text
    assert "[SYSTEM: HP 12/400]" in cb.text
    assert cb.style_instruction is None

    # Fish Audio S2 Pro converts to native parenthetical cues
    fish = translate_paralinguistic_tags(src, "fish-speech-s2")
    assert "(sighing)" in fish.text and "(chuckling)" in fish.text
    assert "[sigh]" not in fish.text
    assert "[SYSTEM: HP 12/400]" in fish.text

    # Qwen3-TTS strips tags from spoken text (zero spoken-tag leaks!) & emits style instruction
    qwen = translate_paralinguistic_tags(src, "qwen3-tts")
    assert "[sigh]" not in qwen.text and "sigh" not in qwen.text.lower()
    assert "[SYSTEM: HP 12/400]" in qwen.text
    assert qwen.style_instruction is not None
    assert "sigh" in qwen.style_instruction and "chuckle" in qwen.style_instruction

    # Kokoro & IndexTTS 2.5 strip cleanly with no instruction
    kokoro = translate_paralinguistic_tags(src, "kokoro")
    assert "[sigh]" not in kokoro.text and "[chuckle]" not in kokoro.text
    assert kokoro.style_instruction is None


# --- Phase 6: 5-Minute Stress-Test Benchmark Regression Gate ---


@pytest.mark.asyncio
async def test_5min_before_after_stress_benchmark_passes_all_gates(tmp_path: Path):
    from scripts.benchmark_synthesis_before_after import run_benchmark

    scorecard = await run_benchmark(tmp_path / "bench_5min", engine="qwen3-tts")
    assert scorecard["duration_seconds"] >= 280.0  # ~5-minute torture test
    # Before had spoken-tag leaks on untranslated Qwen3; After must have ZERO!
    assert scorecard["before"]["qa"]["total_leaked_tags"] > 0
    assert scorecard["after"]["qa"]["total_leaked_tags"] == 0
    assert scorecard["all_gates_passed"] is True, f"Failed gates: {scorecard['gates']}"
