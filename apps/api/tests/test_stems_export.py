"""Tests for Phase 5: Single-Chapter Audacity Multi-Track Stems Export."""

import json
import math
import zipfile
from array import array
from pathlib import Path

from app.services.stems_export import (
    AudacityStemsExportService,
)


def _sine_pcm16(freq_hz: float, num_samples: int, sr: int = 8000, amp: float = 0.4) -> array:
    two_pi_f = 2.0 * math.pi * freq_hz / float(sr)
    return array("h", (int(math.sin(two_pi_f * i) * amp * 32767.0) for i in range(num_samples)))


def test_audacity_stems_zip_contains_master_stems_lof_labels_manifest_and_readme(tmp_path: Path):
    """Verify full ZIP layout, UTF-8 no-BOM labels.txt, .lof syntax, and explicit baked-Foley manifest."""
    sr = 8000
    total_samples = sr * 3
    t_narr = _sine_pcm16(240.0, sr // 2, sr)
    t_elena = _sine_pcm16(440.0, sr // 2, sr)
    t_cameo = _sine_pcm16(520.0, sr // 4, sr)
    atmo = _sine_pcm16(80.0, sr // 4, sr)

    alignments = [
        {
            "segment_id": "__title",
            "order_index": -1,
            "speaker": "Narrator",
            "is_chapter_title": True,
            "start_sample": 0,
            "end_sample": sr // 2,
            "start_ms": 0,
            "end_ms": 500,
        },
        {
            "segment_id": "seg_1",
            "order_index": 0,
            "speaker": "Elena",
            "start_sample": sr,
            "end_sample": sr + sr // 2,
            "start_ms": 1000,
            "end_ms": 1500,
        },
        {
            "segment_id": "seg_2",
            "order_index": 1,
            "speaker": "Guard Cameo",
            "start_sample": 2 * sr,
            "end_sample": 2 * sr + sr // 4,
            "start_ms": 2000,
            "end_ms": 2250,
        },
    ]
    texts = {
        "__title": "Chapter 1: The Vault",
        "seg_1": "Tell me\tthe\ntruth.",  # contains tab & newline that must be sanitized!
        "seg_2": "Halt!",
    }
    atmo_spans = [
        {
            "atmosphere_id": "rain",
            "atmosphere_name": "Rain",
            "volume": 0.2,
            "start_sample": sr,
            "end_sample": 2 * sr,
        }
    ]

    zip_path = tmp_path / "ch1_stems.zip"
    manifest = AudacityStemsExportService.write_stems_zip_to_disk(
        dest_zip_path=zip_path,
        project_title="Shadow of Alexandria",
        chapter_number=1,
        chapter_title="The Vault",
        alignments=alignments,
        text_by_segment_id=texts,
        takes_by_segment_id={"__title": t_narr, "seg_1": t_elena, "seg_2": t_cameo},
        sample_rate=sr,
        total_samples=total_samples,
        master_wav_bytes=b"RIFF_FAKE_MASTER_WAV",
        atmosphere_spans=atmo_spans,
        atmosphere_pcm_by_key={"rain": atmo},
    )

    assert manifest["sample_exact_alignment"] is True
    assert manifest["inline_foley_baked_into_character_stems"] is True
    assert manifest["atmosphere_separated"] is True
    assert manifest["master_included"] == "00_master.wav"

    with zipfile.ZipFile(zip_path, "r") as zf:
        names = set(zf.namelist())
        assert "00_master.wav" in names
        assert "01_narrator.wav" in names
        assert "02_elena.wav" in names
        assert "03_guard_cameo.wav" in names
        assert "90_atmosphere.wav" in names
        assert "project.lof" in names
        assert "labels.txt" in names
        assert "stems_manifest.json" in names
        assert "README.txt" in names

        # Verify project.lof references all stems cleanly
        lof = zf.read("project.lof").decode("utf-8")
        assert 'file "01_narrator.wav"' in lof
        assert 'file "02_elena.wav"' in lof
        assert 'file "03_guard_cameo.wav"' in lof
        assert 'file "90_atmosphere.wav"' in lof

        # Verify labels.txt is UTF-8 without BOM and has exactly 3 tab-separated columns per line
        labels_raw = zf.read("labels.txt")
        assert not labels_raw.startswith(b"\xef\xbb\xbf")
        label_lines = labels_raw.decode("utf-8").strip().split("\n")
        assert len(label_lines) == 3
        for line in label_lines:
            cols = line.split("\t")
            assert len(cols) == 3
        assert "[Elena] Tell me the truth." in label_lines[1]

        # Verify stems_manifest.json round-trips cleanly
        parsed_manifest = json.loads(zf.read("stems_manifest.json").decode("utf-8"))
        assert parsed_manifest["inline_foley_baked_into_character_stems"] is True
        assert parsed_manifest["wav_format"] == "PCM_FLOAT_32"

        # Verify 32-bit float WAV RIFF header on character stem
        elena_wav = zf.read("02_elena.wav")
        assert elena_wav[:4] == b"RIFF"
        assert elena_wav[8:12] == b"WAVE"
