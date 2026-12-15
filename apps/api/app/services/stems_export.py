"""Single-chapter Audacity multi-track stems export service (Spec 3 v2.1).

Exports a DAW-ready ZIP archive containing:
- `00_master.wav` (original stitched chapter mix for reference)
- `01_narrator.wav`, `02_<character>.wav`, ... (32-bit IEEE float WAV stems,
  sample-exact aligned, lossless float32 headroom, including 1-line cameos)
- `90_atmosphere.wav` (optional separated atmosphere bed stem)
- `project.lof` (Audacity 3 List of Files for one-click aligned track import)
- `labels.txt` (UTF-8 without BOM, tab-separated decimal-second segment markers)
- `stems_manifest.json` (explicit metadata including baked inline Foley notice)
- `README.txt` (concise Audacity 3 import & mixing guide)
"""

from __future__ import annotations

import asyncio
import io
import json
import re
import tempfile
import wave
import zipfile
from array import array
from pathlib import Path
from typing import Any

from app.core.config import settings
from app.core.http import get_http_client
from app.models.chapter import ChapterModel
from app.models.project import ProjectModel
from app.models.segment_take import SegmentTakeEditRevisionModel, SegmentTakeModel
from app.models.sfx import SFXModel
from app.services.attachment import AttachmentService, get_s3_client
from app.services.audio_effects import build_atmosphere_spans, generate_synthesized_atmosphere_wav
from app.services.audio_packaging import AudioPackagingService, sanitize_filename_component
from app.services.stem_reconstruction import (
    ReconstructedStem,
    apply_non_destructive_edits_pcm16,
    encode_wav_float32_bytes,
    reconstruct_chapter_stems,
    resolve_alignment_start_sample,
)
from novelova_core.exceptions import NotFoundError, ValidationError
from novelova_core.logging import setup_logger
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

logger = setup_logger("novelova.stems_export")


def build_audacity_lof(
    stems: list[ReconstructedStem],
    chapter_title: str,
    include_master_comment: bool = True,
) -> str:
    """Build an Audacity 3 compatible .lof (List of Files) manifest."""
    lines = [
        f"# Novelova Multi-Track Stems — {chapter_title}",
        "# Open in Audacity 3.x via File -> Open... (keep all .wav files in this folder)",
        "# Import segment markers via File -> Import -> Labels... -> labels.txt",
    ]
    if include_master_comment:
        lines.append("# Uncomment the line below to also load the reference master mix:")
        lines.append('# file "00_master.wav"')
    for stem in stems:
        lines.append(f'file "{stem.filename}"')
    return "\n".join(lines) + "\n"


def build_audacity_labels_txt(
    alignments: list[dict[str, Any]],
    text_by_segment_id: dict[str, str],
    sample_rate: int,
) -> str:
    """Build UTF-8 (no BOM) tab-delimited Audacity region labels (`start\\tend\\tlabel`)."""
    lines: list[str] = []
    for entry in alignments:
        seg_id = str(entry.get("segment_id") or "")
        speaker = (entry.get("speaker") or "Narrator").strip() or "Narrator"
        start_s, is_exact = resolve_alignment_start_sample(entry, sample_rate)
        if is_exact and entry.get("end_sample") is not None:
            end_s = max(start_s, int(entry["end_sample"]))
            start_sec = start_s / float(sample_rate)
            end_sec = end_s / float(sample_rate)
        else:
            start_sec = max(0.0, float(entry.get("start_ms", 0) or 0) / 1000.0)
            end_sec = max(start_sec, float(entry.get("end_ms", start_sec * 1000.0) or 0) / 1000.0)

        raw_text = text_by_segment_id.get(seg_id, "")
        if entry.get("is_chapter_title") and not raw_text:
            raw_text = "Chapter Title"
        clean_preview = re.sub(r"[\r\n\t]+", " ", raw_text).strip()[:100]
        label = f"[{speaker}] {clean_preview}".strip()
        lines.append(f"{start_sec:.6f}\t{end_sec:.6f}\t{label}")
    return "\n".join(lines) + ("\n" if lines else "")


def build_stems_readme(
    *,
    project_title: str,
    chapter_number: int,
    chapter_title: str,
    sample_rate: int,
    has_atmosphere: bool,
    sample_exact: bool,
) -> str:
    """Build concise Audacity 3 import & mixing instructions."""
    lines = [
        f"Novelova Multi-Track Stems — {project_title} (Chapter {chapter_number}: {chapter_title})",
        "=" * 78,
        "",
        "Quick Import into Audacity 3.x:",
        "  1. Unzip this entire folder (keep all .wav files alongside project.lof).",
        "  2. In Audacity: File -> Open... -> select 'project.lof'.",
        "     All Narrator, Character, and Atmosphere tracks will load aligned at 00:00.000.",
        "  3. Optional segment markers: File -> Import -> Labels... -> select 'labels.txt'.",
        "",
        "Included Files:",
        "  - 00_master.wav        Original stitched chapter mix (reference).",
        "  - 01_narrator.wav ...  32-bit IEEE float mono WAV per speaker (full headroom, zero clipping).",
    ]
    if has_atmosphere:
        lines.append(
            "  - 90_atmosphere.wav    Separated ambient atmosphere bed for independent volume/EQ."
        )
    lines.extend(
        [
            "  - project.lof          Audacity batch-import track list.",
            "  - labels.txt           UTF-8 tab-delimited segment timestamps.",
            "  - stems_manifest.json  Machine-readable track peaks, take counts, and alignment flags.",
            "",
            "Technical Notes:",
            f"  - Sample rate: {sample_rate} Hz, 32-bit IEEE float mono PCM WAV.",
            f"  - Sample-exact alignment: {'Yes (0-sample drift)' if sample_exact else 'Legacy millisecond fallback'}.",
            "  - Segment-local voice filters and inline Foley cues are baked into each speaking",
            "    character's stem in v1; scene atmosphere beds are separated onto 90_atmosphere.wav.",
        ]
    )
    return "\n".join(lines) + "\n"


def _read_wav_pcm16_mono(wav_bytes: bytes) -> tuple[array, int]:
    """Decode WAV bytes into mono 16-bit signed PCM `array('h')` and sample rate."""
    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        sr = wf.getframerate()
        nch = wf.getnchannels()
        sw = wf.getsampwidth()
        frames = wf.readframes(wf.getnframes())
    if sw != 2:
        raise ValidationError(f"Unsupported WAV sample width ({sw * 8}-bit); expected 16-bit PCM.")
    samples = array("h")
    samples.frombytes(frames)
    if nch == 2:
        mono = array("h", ((samples[i] + samples[i + 1]) // 2 for i in range(0, len(samples), 2)))
        return mono, sr
    return samples, sr


def _resample_pcm16_linear(samples: array, src_sr: int, dst_sr: int) -> array:
    """Lightweight linear resampler for mismatched take sample rates."""
    if src_sr == dst_sr or len(samples) == 0:
        return samples
    ratio = float(src_sr) / float(dst_sr)
    out_len = max(1, int(round(len(samples) / ratio)))
    out = array("h", [0]) * out_len
    n_src = len(samples)
    for i in range(out_len):
        pos = i * ratio
        idx = int(pos)
        frac = pos - idx
        if idx + 1 < n_src:
            val = samples[idx] * (1.0 - frac) + samples[idx + 1] * frac
        else:
            val = float(samples[min(idx, n_src - 1)])
        out[i] = max(-32768, min(32767, int(round(val))))
    return out


class AudacityStemsExportService:
    """Assembles and packages single-chapter multi-track Audacity stems ZIPs."""

    @staticmethod
    async def _fetch_take_bytes(storage_key: str | None, audio_url: str | None) -> bytes | None:
        # 1. Try local uploads first
        if storage_key:
            local_base = AttachmentService.get_local_storage_dir()
            for cand in (Path(storage_key), local_base / storage_key):
                if cand.is_file() and cand.stat().st_size > 0:
                    return cand.read_bytes()

        # 2. Try S3/R2
        s3 = get_s3_client()
        if s3 and settings.is_r2_configured and storage_key:
            try:
                obj = await asyncio.to_thread(
                    s3.get_object, Bucket=settings.R2_BUCKET, Key=storage_key
                )
                data = obj["Body"].read()
                if data:
                    return data
            except Exception:
                pass

        # 3. Try direct HTTP URL
        if audio_url and (audio_url.startswith("http://") or audio_url.startswith("https://")):
            try:
                resp = await get_http_client().get(audio_url)
                if resp.status_code == 200 and resp.content:
                    return resp.content
            except Exception:
                pass

        return None

    @classmethod
    def write_stems_zip_to_disk(
        cls,
        *,
        dest_zip_path: Path,
        project_title: str,
        chapter_number: int,
        chapter_title: str,
        alignments: list[dict[str, Any]],
        text_by_segment_id: dict[str, str],
        takes_by_segment_id: dict[str, array],
        sample_rate: int,
        total_samples: int,
        master_wav_bytes: bytes | None = None,
        atmosphere_spans: list[dict[str, Any]] | None = None,
        atmosphere_pcm_by_key: dict[str, array] | None = None,
        speaker_gains: dict[str, float] | None = None,
    ) -> dict[str, Any]:
        """Build the complete Audacity stems ZIP directly on disk and return manifest metadata."""
        stems, manifest = reconstruct_chapter_stems(
            alignments=alignments,
            takes_by_segment_id=takes_by_segment_id,
            sample_rate=sample_rate,
            total_samples=total_samples,
            atmosphere_spans=atmosphere_spans,
            atmosphere_pcm_by_key=atmosphere_pcm_by_key,
            speaker_gains=speaker_gains,
        )
        manifest["chapter_number"] = chapter_number
        manifest["chapter_title"] = chapter_title
        manifest["master_included"] = "00_master.wav" if master_wav_bytes else None

        lof_content = build_audacity_lof(
            stems,
            chapter_title=f"Chapter {chapter_number}: {chapter_title}",
            include_master_comment=bool(master_wav_bytes),
        )
        labels_content = build_audacity_labels_txt(alignments, text_by_segment_id, sample_rate)
        readme_content = build_stems_readme(
            project_title=project_title,
            chapter_number=chapter_number,
            chapter_title=chapter_title,
            sample_rate=sample_rate,
            has_atmosphere=bool(manifest.get("atmosphere_separated")),
            sample_exact=bool(manifest.get("sample_exact_alignment")),
        )

        with zipfile.ZipFile(dest_zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            if master_wav_bytes:
                zf.writestr("00_master.wav", master_wav_bytes)
            for stem in stems:
                wav_bytes = encode_wav_float32_bytes(stem.audio_f32, sample_rate)
                zf.writestr(stem.filename, wav_bytes)
            zf.writestr("project.lof", lof_content.encode("utf-8"))
            zf.writestr("labels.txt", labels_content.encode("utf-8"))
            zf.writestr("stems_manifest.json", json.dumps(manifest, indent=2).encode("utf-8"))
            zf.writestr("README.txt", readme_content.encode("utf-8"))

        return manifest

    @classmethod
    async def export_chapter_stems_zip(
        cls,
        *,
        project_id: str,
        chapter_id: str,
        db: AsyncSession,
        include_atmosphere: bool = True,
        include_master: bool = True,
        speaker_gains: dict[str, float] | None = None,
    ) -> tuple[Path, str, dict[str, Any]]:
        """Export a single synthesized chapter as a disk-backed Audacity multi-track stems ZIP."""
        project = (
            await db.execute(select(ProjectModel).where(ProjectModel.id == project_id))
        ).scalar_one_or_none()
        if not project:
            raise NotFoundError(f"Project '{project_id}' not found")

        ch_stmt = (
            select(ChapterModel)
            .where(ChapterModel.id == chapter_id, ChapterModel.project_id == project_id)
            .options(selectinload(ChapterModel.segments))
        )
        chapter = (await db.execute(ch_stmt)).scalar_one_or_none()
        if not chapter:
            raise NotFoundError(f"Chapter '{chapter_id}' not found in project '{project_id}'")

        if not chapter.alignment_json:
            raise ValidationError(
                f"Chapter {chapter.chapter_number} has no alignment metadata. Synthesize the chapter first."
            )

        try:
            alignments = json.loads(chapter.alignment_json)
        except json.JSONDecodeError as exc:
            raise ValidationError(
                f"Corrupted alignment_json for chapter {chapter.chapter_number}: {exc}"
            )

        if not isinstance(alignments, list) or not alignments:
            raise ValidationError("Chapter alignment_json is empty.")

        seg_by_id = {s.id: s for s in chapter.segments}
        text_by_seg_id = {s.id: s.text for s in chapter.segments}
        # Enrich alignment entries with speaker from DB if legacy alignment omitted speaker
        for entry in alignments:
            if not entry.get("speaker"):
                seg_obj = seg_by_id.get(str(entry.get("segment_id") or ""))
                entry["speaker"] = seg_obj.speaker if seg_obj and seg_obj.speaker else "Narrator"

        # Download segment takes concurrently (bounded concurrency = 8)
        sem = asyncio.Semaphore(8)

        async def _load_one(entry: dict[str, Any]) -> tuple[str, bytes | None]:
            async with sem:
                seg_id = str(entry.get("segment_id") or "")
                raw = await cls._fetch_take_bytes(entry.get("storage_key"), entry.get("audio_url"))
                return seg_id, raw

        fetched = await asyncio.gather(*(_load_one(e) for e in alignments))
        takes_by_seg_id: dict[str, array] = {}
        chapter_sr = int(
            next((e["sample_rate"] for e in alignments if e.get("sample_rate")), 24000)
        )
        missing_ids: list[str] = []

        # Load any active non-destructive edit revisions for this chapter's active takes
        edit_rows = (
            (
                await db.execute(
                    select(SegmentTakeEditRevisionModel)
                    .join(
                        SegmentTakeModel,
                        SegmentTakeEditRevisionModel.take_id == SegmentTakeModel.id,
                    )
                    .where(
                        SegmentTakeEditRevisionModel.chapter_id == chapter_id,
                        SegmentTakeEditRevisionModel.is_active == True,  # noqa: E712
                        SegmentTakeModel.is_active == True,  # noqa: E712
                    )
                )
            )
            .scalars()
            .all()
        )
        active_edits_by_seg_id: dict[str, list[dict[str, Any]]] = {
            r.segment_id: list(r.ops_json or []) for r in edit_rows if r.ops_json
        }

        for seg_id, raw_bytes in fetched:
            if not raw_bytes:
                missing_ids.append(seg_id)
                continue
            pcm, sr = _read_wav_pcm16_mono(raw_bytes)
            if sr != chapter_sr:
                pcm = _resample_pcm16_linear(pcm, sr, chapter_sr)
            edit_ops = active_edits_by_seg_id.get(seg_id)
            if edit_ops:
                pcm = apply_non_destructive_edits_pcm16(pcm, chapter_sr, edit_ops)
            takes_by_seg_id[seg_id] = pcm

        if not takes_by_seg_id:
            raise ValidationError(
                f"No individual segment WAV takes were found in storage for Chapter {chapter.chapter_number}. "
                "Re-synthesize this chapter to persist individual takes."
            )

        # Fetch original master WAV if requested
        master_wav_bytes: bytes | None = None
        if include_master and chapter.audio_url:
            try:
                m_bytes, _fmt = await AudioPackagingService.fetch_chapter_raw_audio(
                    chapter, project_id
                )
                master_wav_bytes = m_bytes
            except Exception as exc:
                logger.warning("Could not fetch master WAV for stems export: %s", exc)

        # Determine exact total sample length
        explicit_total = next(
            (int(e["chapter_total_samples"]) for e in alignments if e.get("chapter_total_samples")),
            None,
        )
        if explicit_total and explicit_total > 0:
            total_samples = explicit_total
        else:
            max_end = 0
            for e in alignments:
                sid = str(e.get("segment_id") or "")
                pcm = takes_by_seg_id.get(sid)
                start_s, _ = resolve_alignment_start_sample(e, chapter_sr)
                end_s = start_s + (len(pcm) if pcm is not None else 0)
                if end_s > max_end:
                    max_end = end_s
            total_samples = max_end + int(chapter_sr * 2.0)  # 2s ACX tail

        # Optional atmosphere stem
        atmo_spans: list[dict[str, Any]] = []
        atmo_pcm_map: dict[str, array] = {}
        if include_atmosphere:
            atmo_spans = build_atmosphere_spans(alignments)
            if atmo_spans:
                sfx_rows = list(
                    (await db.execute(select(SFXModel).where(SFXModel.project_id == project_id)))
                    .scalars()
                    .all()
                )
                sfx_by_id = {s.id: s for s in sfx_rows}
                for span in atmo_spans:
                    aid = span.get("atmosphere_id")
                    aname = span.get("atmosphere_name") or "Atmosphere"
                    if aid and aid in sfx_by_id and aid not in atmo_pcm_map:
                        sfx_obj = sfx_by_id[aid]
                        raw_atmo = await cls._fetch_take_bytes(sfx_obj.audio_storage_key, None)
                        if raw_atmo:
                            a_pcm, a_sr = _read_wav_pcm16_mono(raw_atmo)
                            if a_sr != chapter_sr:
                                a_pcm = _resample_pcm16_linear(a_pcm, a_sr, chapter_sr)
                            atmo_pcm_map[aid] = a_pcm
                    if (not aid or aid not in atmo_pcm_map) and aname:
                        clean_k = re.sub(r"[^a-zA-Z0-9]", "", aname).lower()
                        if clean_k not in atmo_pcm_map:
                            proc_wav = generate_synthesized_atmosphere_wav(
                                aname, duration_ms=4000, volume=1.0, sample_rate=chapter_sr
                            )
                            a_pcm, _ = _read_wav_pcm16_mono(proc_wav)
                            atmo_pcm_map[clean_k] = a_pcm

        tmp_file = tempfile.NamedTemporaryFile(
            prefix=f"novelova_stems_ch{chapter.chapter_number}_",
            suffix=".zip",
            delete=False,
        )
        tmp_path = Path(tmp_file.name)
        tmp_file.close()

        manifest = await asyncio.to_thread(
            cls.write_stems_zip_to_disk,
            dest_zip_path=tmp_path,
            project_title=project.title,
            chapter_number=chapter.chapter_number,
            chapter_title=chapter.title,
            alignments=alignments,
            text_by_segment_id=text_by_seg_id,
            takes_by_segment_id=takes_by_seg_id,
            sample_rate=chapter_sr,
            total_samples=total_samples,
            master_wav_bytes=master_wav_bytes,
            atmosphere_spans=atmo_spans,
            atmosphere_pcm_by_key=atmo_pcm_map,
            speaker_gains=speaker_gains,
        )
        if missing_ids:
            manifest["missing_segment_ids"] = missing_ids

        safe_proj = sanitize_filename_component(project.title)
        zip_name = f"{safe_proj} Chapter {chapter.chapter_number} Stems.zip"
        return tmp_path, zip_name, manifest
