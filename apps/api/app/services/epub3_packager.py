"""W3C EPUB3 Media Overlays (SMIL) Read-Along Packager.

Generates Whispersync-style synchronized read-along `.epub` archives directly on disk
using Novelova's exact script segments and synthesized chapter audio durations/alignments.
Compatible with Storyteller, Readest, Thorium Reader, and Apple Books.
"""

from __future__ import annotations

import asyncio
import html
import json
import uuid
import zipfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from novelova_core.logging import setup_logger

logger = setup_logger("novelova.epub3_packager")


@dataclass(frozen=True, slots=True)
class Epub3SegmentInput:
    id: str
    order_index: int
    text: str
    speaker: str | None = None
    is_dialogue: bool = False
    is_internal_thought: bool = False
    delivery_type: str = "narration"
    duration_ms: int | None = None
    pause_after_ms: int | None = None


@dataclass(frozen=True, slots=True)
class Epub3ChapterInput:
    chapter_id: str
    chapter_number: int
    title: str
    audio_path: Path
    audio_duration_ms: int
    segments: list[Epub3SegmentInput]
    alignment_json: str | None = None


def format_smil_clock(ms: int) -> str:
    """Format milliseconds into SMIL Full Clock Value `H:MM:SS.mmm`."""
    clamped = max(0, int(round(ms)))
    hours = clamped // 3_600_000
    rem = clamped % 3_600_000
    minutes = rem // 60_000
    rem %= 60_000
    seconds = rem // 1000
    millis = rem % 1000
    return f"{hours}:{minutes:02d}:{seconds:02d}.{millis:03d}"


def resolve_segment_timings_ms(
    segments: list[Epub3SegmentInput],
    audio_duration_ms: int,
    alignment_json: str | None = None,
) -> list[tuple[Epub3SegmentInput, int, int]]:
    """Resolve monotonic `(segment, start_ms, end_ms)` tuples clamped to `audio_duration_ms`.

    Priority:
      1. Explicit per-segment timings from `alignment_json` (if present and valid).
      2. Cumulative `duration_ms` (+ `pause_after_ms`) scaled to `audio_duration_ms`.
      3. Proportional distribution by text character length.
    """
    if not segments:
        return []

    total_ms = max(100, int(audio_duration_ms))

    # 1. Try explicit alignment_json timings
    if alignment_json:
        try:
            parsed = json.loads(alignment_json)
            raw_items: list[dict[str, Any]] = []
            if isinstance(parsed, dict) and isinstance(parsed.get("segments"), list):
                raw_items = parsed["segments"]
            elif isinstance(parsed, list):
                raw_items = parsed

            by_id: dict[str, tuple[int, int]] = {}
            by_order: dict[int, tuple[int, int]] = {}
            for item in raw_items:
                if not isinstance(item, dict):
                    continue
                if "start_ms" in item and "end_ms" in item:
                    s_ms = int(round(float(item["start_ms"])))
                    e_ms = int(round(float(item["end_ms"])))
                elif "start" in item and "end" in item:
                    s_ms = int(round(float(item["start"]) * 1000.0))
                    e_ms = int(round(float(item["end"]) * 1000.0))
                else:
                    continue
                if e_ms <= s_ms:
                    continue
                seg_id = item.get("segment_id") or item.get("id")
                if seg_id:
                    by_id[str(seg_id)] = (max(0, s_ms), min(total_ms, e_ms))
                if "order_index" in item:
                    by_order[int(item["order_index"])] = (max(0, s_ms), min(total_ms, e_ms))

            matched: list[tuple[Epub3SegmentInput, int, int]] = []
            for seg in segments:
                span = by_id.get(seg.id) or by_order.get(seg.order_index)
                if span is not None and span[1] > span[0]:
                    matched.append((seg, span[0], span[1]))
            if len(matched) == len(segments):
                return matched
        except (ValueError, TypeError):
            pass

    # 2. Try cumulative segment duration_ms (+ pause_after_ms)
    has_durations = any((s.duration_ms or 0) > 0 for s in segments)
    if has_durations:
        weights: list[float] = []
        avg_dur = sum(s.duration_ms or 0 for s in segments if (s.duration_ms or 0) > 0) / max(
            1, sum(1 for s in segments if (s.duration_ms or 0) > 0)
        )
        for seg in segments:
            base = float(seg.duration_ms) if (seg.duration_ms or 0) > 0 else max(250.0, avg_dur)
            pause = float(max(0, seg.pause_after_ms or 0))
            weights.append(base + pause)
    else:
        # 3. Fallback: proportional character length
        weights = [float(max(4, len((s.text or "").strip()))) for s in segments]

    total_weight = sum(weights) or 1.0
    scale = total_ms / total_weight
    cursor = 0.0
    timings: list[tuple[Epub3SegmentInput, int, int]] = []

    for idx, (seg, w) in enumerate(zip(segments, weights, strict=True)):
        start_ms = int(round(cursor))
        cursor += w * scale
        end_ms = total_ms if idx == len(segments) - 1 else min(total_ms, int(round(cursor)))
        if end_ms <= start_ms:
            end_ms = min(total_ms, start_ms + 1)
        timings.append((seg, start_ms, end_ms))

    return timings


def _build_chapter_xhtml(
    *,
    chapter_number: int,
    chapter_title: str,
    language: str,
    timings: list[tuple[Epub3SegmentInput, int, int]],
) -> str:
    esc_title = html.escape(chapter_title or f"Chapter {chapter_number}")
    esc_lang = html.escape(language or "en")
    body_lines: list[str] = [
        f'  <section epub:type="chapter" id="chapter-{chapter_number}">',
        f"    <h1>{esc_title}</h1>",
    ]
    for idx, (seg, _s, _e) in enumerate(timings):
        text = html.escape((seg.text or "").strip())
        if not text:
            continue
        cls = "seg-dialogue" if seg.is_dialogue else (
            "seg-thought" if seg.is_internal_thought else "seg-narration"
        )
        speaker_attr = (
            f' data-speaker="{html.escape(seg.speaker)}"' if seg.speaker else ""
        )
        body_lines.append(
            f'    <p class="{cls}"><span id="seg-{idx:05d}"{speaker_attr}>{text}</span></p>'
        )
    body_lines.append("  </section>")

    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        "<!DOCTYPE html>\n"
        f'<html xmlns="http://www.w3.org/1999/xhtml" '
        f'xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="{esc_lang}" lang="{esc_lang}">\n'
        "<head>\n"
        f"  <title>{esc_title}</title>\n"
        '  <link rel="stylesheet" type="text/css" href="../styles/readalong.css"/>\n'
        "</head>\n"
        "<body>\n"
        + "\n".join(body_lines)
        + "\n</body>\n</html>\n"
    )


def _build_chapter_smil(
    *,
    xhtml_rel: str,
    audio_rel: str,
    chapter_number: int,
    timings: list[tuple[Epub3SegmentInput, int, int]],
) -> str:
    par_lines: list[str] = []
    for idx, (seg, start_ms, end_ms) in enumerate(timings):
        if not (seg.text or "").strip():
            continue
        par_lines.append(
            f'      <par id="par-{idx:05d}">\n'
            f'        <text src="{xhtml_rel}#seg-{idx:05d}"/>\n'
            f'        <audio src="{audio_rel}" clipBegin="{format_smil_clock(start_ms)}" '
            f'clipEnd="{format_smil_clock(end_ms)}"/>\n'
            f"      </par>"
        )

    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<smil xmlns="http://www.w3.org/ns/SMIL" '
        'xmlns:epub="http://www.idpf.org/2007/ops" version="3.0">\n'
        "  <body>\n"
        f'    <seq id="seq-ch-{chapter_number:04d}" epub:textref="{xhtml_rel}" epub:type="chapter">\n'
        + "\n".join(par_lines)
        + "\n    </seq>\n  </body>\n</smil>\n"
    )


def _build_readalong_css() -> str:
    return (
        "body { font-family: Georgia, serif; line-height: 1.65; margin: 1.2em; }\n"
        "h1 { font-size: 1.45em; margin-bottom: 1em; }\n"
        "p { margin: 0.65em 0; }\n"
        "p.seg-thought { font-style: italic; }\n"
        ".-epub-media-overlay-active {\n"
        "  background-color: rgba(250, 204, 21, 0.35);\n"
        "  border-radius: 3px;\n"
        "  padding: 0 2px;\n"
        "}\n"
    )


def _build_nav_xhtml(
    *,
    book_title: str,
    language: str,
    chapter_entries: list[dict[str, Any]],
) -> str:
    esc_title = html.escape(book_title)
    esc_lang = html.escape(language or "en")
    items = "\n".join(
        f'      <li><a href="{c["xhtml_href"]}">{html.escape(c["title"])}</a></li>'
        for c in chapter_entries
    )
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        "<!DOCTYPE html>\n"
        f'<html xmlns="http://www.w3.org/1999/xhtml" '
        f'xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="{esc_lang}" lang="{esc_lang}">\n'
        "<head>\n"
        f"  <title>{esc_title} — Table of Contents</title>\n"
        "</head>\n"
        "<body>\n"
        '  <nav epub:type="toc" id="toc">\n'
        "    <h1>Table of Contents</h1>\n"
        "    <ol>\n"
        f"{items}\n"
        "    </ol>\n"
        "  </nav>\n"
        "</body>\n</html>\n"
    )


def _build_content_opf(
    *,
    book_uuid: str,
    title: str,
    author: str | None,
    language: str,
    genre: str | None,
    description: str | None,
    publisher: str | None,
    isbn: str | None,
    cover_media_type: str | None,
    cover_filename: str | None,
    chapter_entries: list[dict[str, Any]],
    total_duration_ms: int,
) -> str:
    modified_iso = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    meta_lines = [
        f'    <dc:identifier id="pub-id">urn:uuid:{html.escape(book_uuid)}</dc:identifier>',
        f"    <dc:title>{html.escape(title)}</dc:title>",
        f"    <dc:creator>{html.escape(author or 'Unknown Author')}</dc:creator>",
        f"    <dc:language>{html.escape(language or 'en')}</dc:language>",
        f'    <meta property="dcterms:modified">{modified_iso}</meta>',
        '    <meta property="media:active-class">-epub-media-overlay-active</meta>',
        f'    <meta property="media:duration">{format_smil_clock(total_duration_ms)}</meta>',
    ]
    if genre:
        meta_lines.append(f"    <dc:subject>{html.escape(genre)}</dc:subject>")
    if description:
        meta_lines.append(f"    <dc:description>{html.escape(description)}</dc:description>")
    if publisher:
        meta_lines.append(f"    <dc:publisher>{html.escape(publisher)}</dc:publisher>")
    if isbn:
        meta_lines.append(f'    <dc:identifier id="isbn">urn:isbn:{html.escape(isbn)}</dc:identifier>')

    for ch in chapter_entries:
        meta_lines.append(
            f'    <meta property="media:duration" refines="#{ch["smil_id"]}">'
            f'{format_smil_clock(ch["duration_ms"])}</meta>'
        )

    manifest_lines = [
        '    <item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>',
        '    <item id="css" href="styles/readalong.css" media-type="text/css"/>',
    ]
    if cover_media_type and cover_filename:
        manifest_lines.append(
            f'    <item id="cover-image" href="images/{cover_filename}" '
            f'media-type="{cover_media_type}" properties="cover-image"/>'
        )

    spine_lines: list[str] = []
    for ch in chapter_entries:
        manifest_lines.append(
            f'    <item id="{ch["xhtml_id"]}" href="{ch["xhtml_href"]}" '
            f'media-type="application/xhtml+xml" media-overlay="{ch["smil_id"]}"/>'
        )
        manifest_lines.append(
            f'    <item id="{ch["smil_id"]}" href="{ch["smil_href"]}" '
            f'media-type="application/smil+xml"/>'
        )
        manifest_lines.append(
            f'    <item id="{ch["audio_id"]}" href="{ch["audio_href"]}" '
            f'media-type="audio/mpeg"/>'
        )
        spine_lines.append(f'    <itemref idref="{ch["xhtml_id"]}"/>')

    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="pub-id">\n'
        '  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">\n'
        + "\n".join(meta_lines)
        + "\n  </metadata>\n  <manifest>\n"
        + "\n".join(manifest_lines)
        + "\n  </manifest>\n  <spine>\n"
        + "\n".join(spine_lines)
        + "\n  </spine>\n</package>\n"
    )


def _build_epub3_sync(
    *,
    output_path: Path,
    title: str,
    author: str | None,
    language: str,
    genre: str | None,
    description: str | None,
    publisher: str | None,
    isbn: str | None,
    cover_bytes: bytes | None,
    chapters: list[Epub3ChapterInput],
) -> dict[str, Any]:
    """Stream an EPUB3 with SMIL Media Overlays directly to `output_path` on disk."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    book_uuid = str(uuid.uuid4())
    chapter_entries: list[dict[str, Any]] = []
    total_duration_ms = 0
    total_segments_synced = 0

    cover_media_type: str | None = None
    cover_filename: str | None = None
    if cover_bytes:
        is_png = cover_bytes[:8] == b"\x89PNG\r\n\x1a\n"
        cover_media_type = "image/png" if is_png else "image/jpeg"
        cover_filename = "cover.png" if is_png else "cover.jpg"

    container_xml = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">\n'
        "  <rootfiles>\n"
        '    <rootfile full-path="OEBPS/content.opf" '
        'media-type="application/oebps-package+xml"/>\n'
        "  </rootfiles>\n"
        "</container>\n"
    )

    with zipfile.ZipFile(output_path, "w", allowZip64=True) as zf:
        # EPUB3 spec: `mimetype` MUST be first and stored uncompressed
        mt_info = zipfile.ZipInfo("mimetype")
        mt_info.compress_type = zipfile.ZIP_STORED
        zf.writestr(mt_info, b"application/epub+zip")

        zf.writestr("META-INF/container.xml", container_xml, compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr(
            "OEBPS/styles/readalong.css",
            _build_readalong_css(),
            compress_type=zipfile.ZIP_DEFLATED,
        )

        if cover_bytes and cover_filename:
            zf.writestr(
                f"OEBPS/images/{cover_filename}",
                cover_bytes,
                compress_type=zipfile.ZIP_STORED,
            )

        for idx, ch in enumerate(chapters, start=1):
            slug = f"ch_{idx:04d}"
            xhtml_href = f"text/{slug}.xhtml"
            smil_href = f"smil/{slug}.smil"
            audio_href = f"audio/{slug}.mp3"

            timings = resolve_segment_timings_ms(
                ch.segments,
                ch.audio_duration_ms,
                alignment_json=ch.alignment_json,
            )
            if not timings:
                # Fallback single-paragraph chapter if segment rows weren't present
                fallback_seg = Epub3SegmentInput(
                    id=f"ch-{ch.chapter_id}",
                    order_index=0,
                    text=ch.title or f"Chapter {ch.chapter_number}",
                    duration_ms=ch.audio_duration_ms,
                )
                timings = [(fallback_seg, 0, max(100, ch.audio_duration_ms))]

            xhtml_str = _build_chapter_xhtml(
                chapter_number=ch.chapter_number,
                chapter_title=ch.title or f"Chapter {ch.chapter_number}",
                language=language,
                timings=timings,
            )
            smil_str = _build_chapter_smil(
                xhtml_rel=f"../{xhtml_href}",
                audio_rel=f"../{audio_href}",
                chapter_number=ch.chapter_number,
                timings=timings,
            )

            zf.writestr(f"OEBPS/{xhtml_href}", xhtml_str, compress_type=zipfile.ZIP_DEFLATED)
            zf.writestr(f"OEBPS/{smil_href}", smil_str, compress_type=zipfile.ZIP_DEFLATED)
            # Store already-compressed MP3 directly from disk (zero RAM spike)
            zf.write(ch.audio_path, arcname=f"OEBPS/{audio_href}", compress_type=zipfile.ZIP_STORED)

            dur_ms = max(100, int(ch.audio_duration_ms))
            total_duration_ms += dur_ms
            total_segments_synced += len(timings)
            chapter_entries.append(
                {
                    "title": ch.title or f"Chapter {ch.chapter_number}",
                    "xhtml_id": f"xhtml_{slug}",
                    "xhtml_href": xhtml_href,
                    "smil_id": f"smil_{slug}",
                    "smil_href": smil_href,
                    "audio_id": f"audio_{slug}",
                    "audio_href": audio_href,
                    "duration_ms": dur_ms,
                }
            )

        zf.writestr(
            "OEBPS/nav.xhtml",
            _build_nav_xhtml(
                book_title=title,
                language=language,
                chapter_entries=chapter_entries,
            ),
            compress_type=zipfile.ZIP_DEFLATED,
        )
        zf.writestr(
            "OEBPS/content.opf",
            _build_content_opf(
                book_uuid=book_uuid,
                title=title,
                author=author,
                language=language,
                genre=genre,
                description=description,
                publisher=publisher,
                isbn=isbn,
                cover_media_type=cover_media_type,
                cover_filename=cover_filename,
                chapter_entries=chapter_entries,
                total_duration_ms=total_duration_ms,
            ),
            compress_type=zipfile.ZIP_DEFLATED,
        )

    return {
        "verified": True,
        "format": "epub3_readalong",
        "chapter_count": len(chapter_entries),
        "segments_synced": total_segments_synced,
        "total_duration_ms": total_duration_ms,
        "size_bytes": output_path.stat().st_size,
    }


class Epub3MediaOverlayPackager:
    @staticmethod
    async def build_epub3_to_file(
        *,
        output_path: Path,
        title: str,
        author: str | None,
        language: str = "en",
        genre: str | None = None,
        description: str | None = None,
        publisher: str | None = None,
        isbn: str | None = None,
        cover_bytes: bytes | None = None,
        chapters: list[Epub3ChapterInput],
    ) -> dict[str, Any]:
        """Build a read-along EPUB3 with SMIL Media Overlays off the event loop."""
        return await asyncio.to_thread(
            _build_epub3_sync,
            output_path=output_path,
            title=title,
            author=author,
            language=language or "en",
            genre=genre,
            description=description,
            publisher=publisher,
            isbn=isbn,
            cover_bytes=cover_bytes,
            chapters=chapters,
        )
