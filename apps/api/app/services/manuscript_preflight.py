"""Production-Grade Manuscript Pre-Flight Studio Service.

Provides fast, resilient, non-destructive pre-processing for raw novel uploads
(EPUB, ZIP of chapters, PDF, DOCX, TXT, MD):
1. Universal bounded extraction with encoding detection, DRM/zip-bomb/scanned-PDF guards.
2. Fast deterministic structural scan:
   - Front/back matter & non-chapter detection (cover, thumbnail, TOC, copyright, afterword)
   - Cross-chapter repeated boilerplate line detection (translator credits, watermarks, promos)
   - Duplicate chapter & duplicate in-body heading detection
   - Broken/truncated chapter title detection
   - Inline numeric footnote (`[1]`, `[2]`, `¹²³`) & stray URL detection
   - Wall-of-text chapter detection + 100% word-preserving paragraph/dialogue reflow
3. Optional fast AI diagnosis pass on ONLY the compact (~4 KB) structural snapshot,
   with strict regex/safety validation, timeout/retry, and graceful offline fallback.
4. Non-destructive apply that writes a new TTS-ready `.txt` Attachment while preserving
   the original raw Attachment untouched for instant 1-click rollback.
"""

from __future__ import annotations

import asyncio
import hashlib
import html
import io
import json
import posixpath
import re
import unicodedata
import urllib.parse
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
from app.core.config import settings
from app.schemas.preflight import (
    PreflightApplyMetrics,
    PreflightBoilerplateRule,
    PreflightCleanupPlan,
    PreflightDuplicateChapterItem,
    PreflightReflowPreview,
    PreflightReportResponse,
    PreflightSkippedSectionItem,
    PreflightStats,
    PreflightTitleFixItem,
)
from app.services.parser import ManuscriptParserService
from novelova_core.exceptions import ValidationError
from novelova_core.logging import setup_logger

logger = setup_logger("novelova.preflight")

MAX_ZIP_FILES = 15_000
MAX_ZIP_UNCOMPRESSED_BYTES = (
    500 * 1024 * 1024
)  # 500 MB text-content guard (ignores EPUB images/fonts)
WALL_OF_TEXT_PARA_CHARS = 1200
WALL_OF_TEXT_CHAPTER_CHARS = 1500

ProgressCallback = Callable[[int, str, str, int, int], None]
CancelCheck = Callable[[], bool]


class PreflightCancelledError(Exception):
    """Raised internally when a user cancels an in-flight preflight background job."""


# Natural sorting helper ("Chapter 2" before "Chapter 10")
_NAT_SORT_RE = re.compile(r"(\d+)")

# Optional leading volume/book/part/arc prefix before a chapter keyword
# Matches: "Vol 2. ", "Vol. 2 - ", "Volume II: ", "Book 3, ", "Part 2 / ", "[Vol 2] ", "V2 "
_VOLUME_PREFIX_SRC = (
    r"(?:(?:\[|【|\()?\s*"
    r"(?:(?:volume|vol\.?|book|bk\.?|part|pt\.?|arc|season)\s*(?:\d+|[IVXLCDM]+)|v\.?\s*\d+)"
    r"\s*(?:\]|】|\))?\s*"
    r"(?:[:.\-–—,/|]\s*|\s+))"
)

_STRIP_VOLUME_PREFIX_RE = re.compile(
    r"^\s*"
    + _VOLUME_PREFIX_SRC
    + r"(?=(?:\[|【|\()?\s*(?:chapter|ch\.?|episode|ep\.?|prologue|epilogue|interlude|side\s+story|extra|afterword)\b)",
    flags=re.IGNORECASE,
)

# Chapter heading detection for plain TXT / MD / PDF / DOCX
_CHAPTER_HEADING_RE = re.compile(
    r"^\s*(?:" + _VOLUME_PREFIX_SRC + r")?"
    r"(?:chapter|ch\.?|episode|ep\.?|prologue|epilogue|interlude|side\s+story|extra|afterword)"
    r"(?:\s+(?:\d+|[IVXLCDM]+))?"
    r"(?:\s*[:\-–—.]\s*.*|\s+.*)?$",
    flags=re.IGNORECASE,
)

_CHAPTER_NUMBER_RE = re.compile(
    r"\b(?:chapter|ch\.?|episode|ep\.?)\s*(\d+)\b",
    flags=re.IGNORECASE,
)

_FRONT_BACK_TITLE_RE = re.compile(
    r"^(?:cover|title\s*page|copyright|table\s+of\s+contents|contents|toc|"
    r"dedication|acknowledg(?:e)?ments?|synopsis|blurb|introduction|preface|"
    r"foreword|about\s+the\s+author|author(?:'s)?\s+note|translator(?:'s)?\s+note|"
    r"glossary|cast\s+of\s+characters|illustrations?|gallery|thumbnail|colophon|"
    r"index|afterword|postscript)$",
    flags=re.IGNORECASE,
)

_EPUB_SKIP_FILENAME_RE = re.compile(
    r"(?:^|/)(?:cover|titlepage|title_page|toc|nav|copyright|colophon|dedication|"
    r"acknowledg|about|blurb|synopsis|frontmatter|backmatter|illustration|gallery)\b",
    flags=re.IGNORECASE,
)

# Known boilerplate / scraper / translator patterns (matched per-line)
_KNOWN_BOILERPLATE_PATTERNS: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    (
        "bp_translator_credits",
        "Translator / Editor credit lines",
        re.compile(
            r"^\s*(?:translator|editor|proofreader|tl|ed|pr|translated\s+by|edited\s+by)\s*[:：\-–—]\s*.{1,120}$",
            flags=re.IGNORECASE,
        ),
    ),
    (
        "bp_site_watermark",
        "Website watermarks & 'read at' links",
        re.compile(
            r"(?:read\s+(?:latest|more|full|free)?\s*chapters?\s+(?:at|on|only\s+on)|"
            r"visit\s+(?:https?://|www\.)|"
            r"this\s+chapter\s+(?:is\s+)?(?:updated|uploaded|hosted)\s+(?:by|at|on)|"
            r"freewebnovel|novelfull|lightnovelpub|boxnovel|webnovel\.com|wuxiaworld|ranobes|novelbin|oceanofpdf(?:\.com)?)",
            flags=re.IGNORECASE,
        ),
    ),
    (
        "bp_author_promo",
        "Patreon / Discord / Coin-unlock promos",
        re.compile(
            r"(?:join\s+(?:our|my)\s+(?:discord|patreon)|"
            r"support\s+(?:us|the\s+author|me)\s+on\s+(?:patreon|ko-?fi)|"
            r"unlock\s+(?:advance|privilege|bonus)\s+chapters?|"
            r"don't\s+forget\s+to\s+(?:vote|bookmark|leave\s+a\s+review|power\s+stone))",
            flags=re.IGNORECASE,
        ),
    ),
    (
        "bp_tl_note",
        "Translator / Author note lines",
        re.compile(
            r"^\s*(?:tl/?n|t/n|tn|tl\s+note|translator(?:'s)?\s+note|author(?:'s)?\s+note|a/n)\s*[:：\-–—]\s*.+$",
            flags=re.IGNORECASE,
        ),
    ),
)

# Inline numeric footnotes like [1], [2], [14] or superscript digits ¹²³
# Strictly ignores SSML-lite ([pause ...], [slow], [spell]) and LitRPG brackets ([Level Up!])
_INLINE_NUMERIC_FOOTNOTE_RE = re.compile(r"(?:\s*\[\d{1,3}\])|(?:[¹²³⁴⁵⁶⁷⁸⁹⁰]+)")
_STRAY_URL_RE = re.compile(
    r"\b(?:https?://\S+|www\.[a-z0-9\-]+\.[a-z]{2,}\S*)", flags=re.IGNORECASE
)
_SEPARATOR_LINE_RE = re.compile(r"^\s*[\*\-_=~•·◆◇■□★☆]{3,}\s*$")
_ZERO_WIDTH_RE = re.compile(r"[\u200b\u200c\u200d\ufeff\u00ad]")

# Abbreviation guard for safe wall-of-text sentence splitting
_ABBR_DOT_RE = re.compile(
    r"\b(Mr|Mrs|Ms|Dr|Prof|Sr|Jr|St|Mt|Capt|Cmdr|Gen|Col|Lt|Maj|Sgt|Rev|Hon|Esq|vs|etc|e\.g|i\.e|U\.S|U\.K)\.",
    flags=re.IGNORECASE,
)

# Suspicious truncated-title heuristics
_DOUBLE_COLON_RE = re.compile(r"^(Chapter\s*\d+)\s*[:'\" ]*:\s*(.+)$", flags=re.IGNORECASE)
_END_PREFIX_RE = re.compile(r"\[END\]\s*[-–—:]\s*", flags=re.IGNORECASE)
_TRUNCATED_SUFFIX_FIXES: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(r"\b([A-Za-z]{3,}men)$"),
        r"\1t",
    ),  # Settlemen -> Settlement, Assignmen -> Assignment
    (re.compile(r"\b([A-Za-z]{2,}igh)$"), r"\1t"),  # Figh -> Fight
    (re.compile(r"\b([A-Za-z]{2,}igh)t?$", re.IGNORECASE), r"\1t"),
)

_HTML_TAG_STRIP_RE = re.compile(r"<[^>]+>")
_HEAD_TAG_RE = re.compile(r"<head\b[^>]*>.*?</head>", flags=re.IGNORECASE | re.DOTALL)
_SUP_TAG_RE = re.compile(r"<sup\b[^>]*>.*?</sup>", flags=re.IGNORECASE | re.DOTALL)
_SCRIPT_STYLE_RE = re.compile(
    r"<(?:script|style|nav)\b[^>]*>.*?</(?:script|style|nav)>", flags=re.IGNORECASE | re.DOTALL
)
_BLOCK_SPLIT_RE = re.compile(
    r"</?(?:p|div|br|h[1-6]|li|blockquote|tr|section|article)\b[^>]*>", flags=re.IGNORECASE
)
_DIVIDER_TITLE_RE = re.compile(
    r"^(?:volume|vol\.?|book|part|act|arc)\s*(?:\d+|[IVXLCDM]+)?(?:\s*[:\-–—].*)?$",
    flags=re.IGNORECASE,
)


@dataclass
class RawSection:
    index: int
    title: str
    paragraphs: list[str]
    source_hint: str = ""
    chapter_number: int | None = None

    @property
    def word_count(self) -> int:
        return sum(len(p.split()) for p in self.paragraphs)

    @property
    def char_count(self) -> int:
        return sum(len(p) for p in self.paragraphs)

    @property
    def preview(self) -> str:
        joined = " ".join(self.paragraphs[:2]).strip()
        return joined[:180] + ("…" if len(joined) > 180 else "")


def _natural_sort_key(text: str) -> list[Any]:
    return [int(tok) if tok.isdigit() else tok.lower() for tok in _NAT_SORT_RE.split(text)]


def _normalize_line_for_freq(line: str) -> str:
    clean = unicodedata.normalize("NFKC", line).strip().lower()
    clean = re.sub(r"\d+", "#", clean)
    clean = re.sub(r"\s+", " ", clean)
    return clean


def _normalize_text_basic(raw: str) -> str:
    text = unicodedata.normalize("NFKC", raw)
    text = text.replace("\x00", "")
    text = _ZERO_WIDTH_RE.sub("", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return text


def _decode_bytes_with_encoding(data: bytes) -> tuple[str, str]:
    for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            return data.decode(enc), enc
        except Exception:
            continue
    return data.decode("utf-8", errors="ignore"), "utf-8 (lossy)"


def _html_to_paragraphs(raw_html: str) -> tuple[str | None, list[str]]:
    """Extract optional heading + clean paragraphs from EPUB/HTML markup while removing <head> and <sup> footnotes."""
    cleaned = _HEAD_TAG_RE.sub(" ", raw_html)
    cleaned = _SCRIPT_STYLE_RE.sub(" ", cleaned)
    cleaned = _SUP_TAG_RE.sub("", cleaned)

    heading: str | None = None
    h_match = re.search(r"<h[1-3]\b[^>]*>(.*?)</h[1-3]>", cleaned, flags=re.IGNORECASE | re.DOTALL)
    if h_match:
        heading = html.unescape(_HTML_TAG_STRIP_RE.sub(" ", h_match.group(1)))
        heading = re.sub(r"\s+", " ", heading).strip() or None
        # Remove the extracted heading element so it is not duplicated as body paragraph 0
        cleaned = cleaned[: h_match.start()] + " " + cleaned[h_match.end() :]

    parts = _BLOCK_SPLIT_RE.split(cleaned)
    paragraphs: list[str] = []
    for part in parts:
        txt = html.unescape(_HTML_TAG_STRIP_RE.sub("", part))
        txt = _normalize_text_basic(txt)
        txt = re.sub(r"[ \t]+", " ", txt).strip()
        if txt:
            paragraphs.append(txt)
    return heading, paragraphs


def _extract_chapter_number(title: str) -> int | None:
    m = _CHAPTER_NUMBER_RE.search(title or "")
    if m:
        try:
            return int(m.group(1))
        except ValueError:
            return None
    return None


def _split_plain_text_into_sections(text: str) -> list[RawSection]:
    """Split a plain-text manuscript into structured chapter sections."""
    norm = _normalize_text_basic(text)
    lines = norm.split("\n")

    sections: list[RawSection] = []
    cur_title = "Front Matter"
    cur_paras: list[str] = []
    para_buf: list[str] = []

    def _flush_para() -> None:
        nonlocal para_buf
        if para_buf:
            joined = " ".join(p.strip() for p in para_buf if p.strip()).strip()
            if joined:
                cur_paras.append(joined)
            para_buf = []

    def _flush_section() -> None:
        nonlocal cur_paras
        _flush_para()
        if cur_paras or (sections and cur_title != "Front Matter"):
            sections.append(
                RawSection(
                    index=len(sections),
                    title=cur_title,
                    paragraphs=cur_paras,
                    chapter_number=_extract_chapter_number(cur_title),
                )
            )
            cur_paras = []

    for line in lines:
        stripped = line.strip()
        if not stripped:
            _flush_para()
            continue

        # Detect chapter heading on its own short line
        if len(stripped) <= 140 and _CHAPTER_HEADING_RE.match(stripped):
            # Avoid false positive on dialogue lines like '"Chapter 1 was wild," he said.'
            if not stripped.startswith(('"', "“", "'", "‘", "—", "-")):
                _flush_section()
                cur_title = _STRIP_VOLUME_PREFIX_RE.sub("", stripped).strip() or stripped
                continue

        para_buf.append(stripped)
        # In most novel .txt files, each non-empty line is already a paragraph
        _flush_para()

    _flush_section()
    if not sections and norm.strip():
        paras = [p.strip() for p in re.split(r"\n\s*\n+", norm) if p.strip()]
        sections.append(RawSection(index=0, title="Chapter 1", paragraphs=paras, chapter_number=1))
    return sections


def extract_structured_sections(
    data: bytes,
    filename: str,
    *,
    progress_cb: ProgressCallback | None = None,
    cancel_check: CancelCheck | None = None,
    progress_start: int = 10,
    progress_end: int = 45,
) -> tuple[list[RawSection], str, str]:
    """Extract structured sections from EPUB, ZIP of chapters, PDF, DOCX, or TXT/MD.

    Returns `(sections, source_format, detected_encoding)`.
    """
    if not data:
        raise ValidationError("Uploaded manuscript file is empty.")

    def _emit(frac: float, label: str, done: int = 0, total: int = 0) -> None:
        if cancel_check and cancel_check():
            raise PreflightCancelledError("Pre-flight job cancelled by user.")
        if progress_cb:
            pct = progress_start + int(
                round(max(0.0, min(1.0, frac)) * (progress_end - progress_start))
            )
            progress_cb(pct, "extracting_sections", label, done, total)

    ext = Path(filename or "manuscript.txt").suffix.lower().lstrip(".")

    # 1. EPUB
    if ext == "epub":
        try:
            with zipfile.ZipFile(io.BytesIO(data), "r") as zf:
                infos = zf.infolist()
                names = [i.filename for i in infos]
                name_set = set(names)
                if len(names) > MAX_ZIP_FILES:
                    raise ValidationError("EPUB archive exceeds maximum safe file limit.")
                # Only count uncompressed text/HTML entries (ignore embedded cover/illustration images & fonts)
                text_uncomp = sum(
                    i.file_size
                    for i in infos
                    if i.filename.lower().endswith(
                        (".xhtml", ".html", ".htm", ".xml", ".opf", ".ncx", ".txt")
                    )
                )
                if text_uncomp > MAX_ZIP_UNCOMPRESSED_BYTES:
                    raise ValidationError(
                        "EPUB uncompressed text content exceeds 500 MB safety limit."
                    )

                # Check for DRM encryption on XHTML content
                if "META-INF/encryption.xml" in name_set:
                    enc_xml = zf.read("META-INF/encryption.xml").decode("utf-8", errors="ignore")
                    if ".xhtml" in enc_xml.lower() or ".html" in enc_xml.lower():
                        raise ValidationError(
                            "This EPUB is DRM-encrypted and cannot be read. Please upload a DRM-free EPUB or TXT."
                        )

                spine_paths: list[str] = []
                opf_files = [n for n in names if n.lower().endswith(".opf")]
                if opf_files:
                    opf_path = opf_files[0]
                    opf_dir = posixpath.dirname(opf_path)
                    try:
                        root = ET.fromstring(zf.read(opf_path))
                        manifest: dict[str, str] = {}
                        for item in root.iter():
                            if item.tag.endswith("item"):
                                iid = item.attrib.get("id")
                                href = item.attrib.get("href")
                                if iid and href:
                                    # Decode URL-encoded hrefs (e.g. Chapter%201.xhtml) and normalize ../ paths
                                    clean_href = urllib.parse.unquote(href.split("#", 1)[0])
                                    joined = (
                                        posixpath.join(opf_dir, clean_href)
                                        if opf_dir
                                        else clean_href
                                    )
                                    norm_path = posixpath.normpath(joined).lstrip("/")
                                    if norm_path in name_set:
                                        manifest[iid] = norm_path
                                    elif joined.lstrip("/") in name_set:
                                        manifest[iid] = joined.lstrip("/")
                        for itemref in root.iter():
                            if itemref.tag.endswith("itemref"):
                                idref = itemref.attrib.get("idref")
                                if idref and idref in manifest:
                                    spine_paths.append(manifest[idref])
                    except Exception:
                        spine_paths = []

                if not spine_paths:
                    spine_paths = sorted(
                        [n for n in names if n.lower().endswith((".xhtml", ".html", ".htm"))],
                        key=_natural_sort_key,
                    )

                total_sp = len(spine_paths)
                sections: list[RawSection] = []
                step = max(1, total_sp // 40)
                for idx_sp, sp in enumerate(spine_paths):
                    if idx_sp % step == 0 or idx_sp == total_sp - 1:
                        _emit(
                            (idx_sp + 1) / float(max(1, total_sp)),
                            f"Extracting EPUB chapters ({idx_sp + 1:,} / {total_sp:,})…",
                            idx_sp + 1,
                            total_sp,
                        )
                    try:
                        raw_html = zf.read(sp).decode("utf-8", errors="ignore")
                    except Exception:
                        continue
                    heading, paras = _html_to_paragraphs(raw_html)
                    title = heading or (paras[0][:120] if paras else Path(sp).stem)
                    sections.append(
                        RawSection(
                            index=len(sections),
                            title=title,
                            paragraphs=paras,
                            source_hint=sp,
                            chapter_number=_extract_chapter_number(title)
                            or _extract_chapter_number(sp),
                        )
                    )
                if not sections:
                    raise ValidationError("EPUB contained no readable HTML/XHTML chapters.")
                return sections, "EPUB", "utf-8"
        except (ValidationError, PreflightCancelledError):
            raise
        except zipfile.BadZipFile as exc:
            raise ValidationError("Invalid or corrupted EPUB archive.") from exc

    # 2. ZIP of chapter files
    if ext == "zip":
        try:
            with zipfile.ZipFile(io.BytesIO(data), "r") as zf:
                infos = zf.infolist()
                if len(infos) > MAX_ZIP_FILES:
                    raise ValidationError(
                        "ZIP archive exceeds maximum safe file limit (15,000 files)."
                    )
                chapter_entries = [
                    i
                    for i in infos
                    if not i.is_dir()
                    and "__MACOSX" not in i.filename
                    and not Path(i.filename).name.startswith(".")
                    and Path(i.filename).suffix.lower()
                    in (".txt", ".md", ".html", ".xhtml", ".htm")
                ]
                if sum(i.file_size for i in chapter_entries) > MAX_ZIP_UNCOMPRESSED_BYTES:
                    raise ValidationError(
                        "ZIP uncompressed text content exceeds 500 MB safety limit."
                    )

                chapter_entries.sort(key=lambda i: _natural_sort_key(i.filename))
                if not chapter_entries:
                    raise ValidationError(
                        "ZIP archive contained no .txt, .md, or .html chapter files."
                    )

                total_ce = len(chapter_entries)
                step = max(1, total_ce // 40)
                sections = []
                detected_enc = "utf-8"
                for idx_ce, info in enumerate(chapter_entries):
                    if idx_ce % step == 0 or idx_ce == total_ce - 1:
                        _emit(
                            (idx_ce + 1) / float(max(1, total_ce)),
                            f"Extracting ZIP chapters ({idx_ce + 1:,} / {total_ce:,})…",
                            idx_ce + 1,
                            total_ce,
                        )
                    raw_b = zf.read(info.filename)
                    txt, detected_enc = _decode_bytes_with_encoding(raw_b)
                    if Path(info.filename).suffix.lower() in (".html", ".xhtml", ".htm"):
                        heading, paras = _html_to_paragraphs(txt)
                        title = heading or Path(info.filename).stem.replace("_", " ").strip()
                    else:
                        norm = _normalize_text_basic(txt)
                        paras = [p.strip() for p in norm.split("\n") if p.strip()]
                        # Prefer first line if it looks like a chapter heading, else filename stem
                        if paras and len(paras[0]) <= 140 and _CHAPTER_HEADING_RE.match(paras[0]):
                            title = paras[0]
                            paras = paras[1:]
                        else:
                            title = Path(info.filename).stem.replace("_", " ").strip()
                    sections.append(
                        RawSection(
                            index=len(sections),
                            title=title,
                            paragraphs=paras,
                            source_hint=info.filename,
                            chapter_number=_extract_chapter_number(title)
                            or _extract_chapter_number(info.filename),
                        )
                    )
                return sections, "ZIP", detected_enc
        except (ValidationError, PreflightCancelledError):
            raise
        except zipfile.BadZipFile as exc:
            raise ValidationError("Invalid or corrupted ZIP archive.") from exc

    # 3. PDF
    if ext == "pdf":
        _emit(0.3, "Extracting text from PDF pages…")
        text = ManuscriptParserService.extract_from_pdf_bytes(data)
        if len(text.strip()) < 40:
            raise ValidationError(
                "Could not extract readable text from this PDF. It appears to be a scanned image PDF — please run OCR or upload an EPUB/TXT."
            )
        _emit(0.9, "Splitting PDF into chapters…")
        return _split_plain_text_into_sections(text), "PDF", "utf-8"

    # 4. DOCX
    if ext == "docx":
        _emit(0.4, "Extracting paragraphs from DOCX…")
        text = ManuscriptParserService.extract_from_docx_bytes(data)
        if not text.strip():
            raise ValidationError("DOCX file contained no readable text.")
        _emit(0.9, "Splitting DOCX into chapters…")
        return _split_plain_text_into_sections(text), "DOCX", "utf-8"

    # 5. Plain text / MD / RTF
    _emit(0.4, "Decoding manuscript text…")
    text, enc = _decode_bytes_with_encoding(data)
    if not text.strip():
        raise ValidationError("Manuscript file contains no readable text.")
    _emit(0.9, "Detecting chapter boundaries…")
    return _split_plain_text_into_sections(text), (ext.upper() or "TXT"), enc


def _count_normalized_words(text: str) -> int:
    return len(re.findall(r"[A-Za-z0-9']+", text))


def reflow_wall_of_text_paragraph(paragraph: str, target_para_chars: int = 460) -> list[str]:
    """Safely reflow a massive wall-of-text paragraph into natural audiobook paragraphs.

    - Splits cleanly on dialogue quote boundaries (e.g. `...said. “Hello!” Next...`)
    - Groups narrative sentences into natural 3-4 sentence paragraphs (~400-650 chars)
    - Enforces a strict 100% word-preservation invariant (falls back to original if word count diverges)
    """
    src = (paragraph or "").strip()
    if len(src) < WALL_OF_TEXT_PARA_CHARS:
        return [src] if src else []

    orig_words = _count_normalized_words(src)
    # Protect abbreviations and decimals from sentence splitting
    safe = _ABBR_DOT_RE.sub(lambda m: m.group(0).replace(".", "__ABBR__"), src)
    safe = re.sub(r"(\d)\.(\d)", r"\1__DEC__\2", safe)

    # Split into sentence units while keeping closing quotes attached to their sentence
    raw_sentences = re.sub(r'([.!?]["”’\']?)\s+(?=[A-Z“"\'‘])', r"\1\n", safe).split("\n")
    sentences = [
        s.replace("__ABBR__", ".").replace("__DEC__", ".").strip()
        for s in raw_sentences
        if s.strip()
    ]
    if len(sentences) <= 2:
        return [src]

    out_paras: list[str] = []
    buf: list[str] = []
    buf_len = 0

    def _is_dialogue_sentence(s: str) -> bool:
        return (
            s.startswith(('"', "“", "'", "‘"))
            or ('"' in s and s.count('"') >= 2)
            or ("“" in s and "”" in s)
        )

    for sent in sentences:
        starts_quote = sent.startswith(('"', "“"))
        if starts_quote and buf:
            out_paras.append(" ".join(buf))
            buf = [sent]
            buf_len = len(sent)
            continue

        if buf and (
            buf_len + len(sent) > target_para_chars
            or (_is_dialogue_sentence(buf[-1]) and not starts_quote and buf_len > 140)
        ):
            out_paras.append(" ".join(buf))
            buf = [sent]
            buf_len = len(sent)
        else:
            buf.append(sent)
            buf_len += len(sent) + 1

    if buf:
        out_paras.append(" ".join(buf))

    # Strict word-preservation safety invariant
    new_words = sum(_count_normalized_words(p) for p in out_paras)
    if new_words != orig_words:
        logger.warning(
            "Wall-of-text reflow word mismatch (%d vs %d); preserving original paragraph.",
            new_words,
            orig_words,
        )
        return [src]

    return out_paras


def _is_duplicate_in_body_heading(line: str, heading: str) -> bool:
    stripped = unicodedata.normalize("NFKC", line).strip()
    if not stripped or len(stripped) > 160:
        return False
    # Never treat dialogue lines as duplicate headings
    if stripped.startswith(('"', "“", "'", "‘")):
        return False
    l_norm = re.sub(r"[^a-z0-9]", "", stripped.lower())
    h_norm = re.sub(r"[^a-z0-9]", "", unicodedata.normalize("NFKC", heading).lower())
    if not l_norm or not h_norm:
        return False
    if l_norm == h_norm:
        return True
    # Match any heading-like line that carries the same chapter number as the section heading
    # (e.g. heading="Chapter 3" vs in-body="Chapter 3 – Great Train Raid (1)",
    # or heading="Chapter 1 - To The Empire'S Capital (1)" vs "Chapter 1 – To the Empire’s Capital (1)")
    if _CHAPTER_HEADING_RE.match(stripped):
        mh = _CHAPTER_NUMBER_RE.search(heading)
        ml = _CHAPTER_NUMBER_RE.search(stripped)
        if mh and ml and mh.group(1) == ml.group(1):
            return True
    return False


def _prefer_richer_heading(current_title: str, in_body_heading: str) -> str:
    """When an EPUB <h1> is bare (e.g. 'Chapter 3') and the in-body heading has the real subtitle
    (e.g. 'Chapter 3 – Great Train Raid (1)'), promote the richer in-body heading."""
    cur = current_title.strip()
    cand = in_body_heading.strip()
    if not cand or len(cand) > 160:
        return cur
    # Bare "Chapter N" -> promote "Chapter N – Subtitle"
    if re.fullmatch(r"(?:chapter|ch\.?|episode|ep\.?)\s*\d+", cur, flags=re.IGNORECASE):
        if len(cand) > len(cur) + 2:
            return cand
    # Prefer proper casing over scraper Title-Case artifacts like "Empire’S"
    if re.search(r"['’][A-Z]\b", cur) and not re.search(r"['’][A-Z]\b", cand):
        return cand
    return cur


def _propose_deterministic_title_fix(title: str) -> tuple[str, str] | None:
    """Detect and repair common scraper-corrupted chapter headings."""
    raw = unicodedata.normalize("NFKC", title).strip()
    fixed = raw
    reasons: list[str] = []

    if _END_PREFIX_RE.search(fixed):
        fixed = _END_PREFIX_RE.sub("", fixed).strip()
        reasons.append("Removed [END] prefix")

    m_dc = _DOUBLE_COLON_RE.match(fixed)
    if m_dc and (": :" in fixed or "::" in fixed or ": :" in raw):
        fixed = f"{m_dc.group(1)}: {m_dc.group(2).strip()}"
        reasons.append("Normalized duplicate colons")

    # Common scraper-truncated trailing "-men" -> "-ment" (e.g. Settlemen -> Settlement)
    if re.search(r"\b[A-Za-z]{4,}men$", fixed) and not re.search(
        r"\b(?:women|gentlemen|fishermen|policemen|horsemen|swordsmen|tradesmen|noblemen|kinsmen|watchmen|guardsmen|firemen|workmen|salesmen|craftsmen|marksmen|statesmen|madmen|omen|amen|specimen|abdomen|regimen)$",
        fixed,
        flags=re.IGNORECASE,
    ):
        fixed = fixed + "t"
        reasons.append("Repaired truncated '-ment' suffix")

    if fixed != raw:
        return fixed, "; ".join(reasons)
    return None


def _is_wall_of_text_section(sec: RawSection) -> bool:
    if sec.char_count >= WALL_OF_TEXT_CHAPTER_CHARS and len(sec.paragraphs) <= 2:
        return True
    return any(len(p) >= WALL_OF_TEXT_PARA_CHARS for p in sec.paragraphs)


async def _run_ai_diagnosis_on_snapshot(
    sections: list[RawSection],
    skipped_indices: set[int],
    existing_rule_patterns: set[str],
) -> tuple[str, str | None, str | None, bool, dict[str, Any]]:
    """Run a single fast (~3-6s) AI diagnosis pass on a tiny structural snapshot of the book.

    Returns `(ai_status, ai_summary, ai_warning, ai_retryable, ai_payload)`.
    Never raises — always degrades gracefully to deterministic scan on any failure.
    """
    api_key = (settings.DEEPSEEK_API_KEY or "").strip()
    if not api_key:
        return (
            "fallback",
            None,
            "AI diagnosis skipped (no DeepSeek API key configured). Deterministic pre-flight scan completed.",
            False,
            {},
        )

    # Build a compact snapshot (<5 KB)
    head_items = [
        {"i": s.index, "t": s.title[:100], "w": s.word_count, "hint": s.source_hint[:60]}
        for s in sections[:20]
    ]
    tail_items = (
        [
            {"i": s.index, "t": s.title[:100], "w": s.word_count, "hint": s.source_hint[:60]}
            for s in sections[-10:]
            if s.index >= 20
        ]
        if len(sections) > 20
        else []
    )
    # Candidate unusual titles (short/weird/truncated-looking)
    unusual_titles = []
    for s in sections:
        if s.index in skipped_indices:
            continue
        t = s.title.strip()
        if (
            t
            and (
                re.search(r"[a-z]{3,}(?:men|igh|es|ou|en|in|al)$", t)
                and not t.endswith(("ing", "ion", "ted", "ies", "men", "ess", "ous", "est"))
            )
            or ": :" in t
            or "  " in t
        ):
            unusual_titles.append({"i": s.index, "t": t[:100]})
        if len(unusual_titles) >= 40:
            break

    # Top recurring lines not already covered
    line_counts: Counter[str] = Counter()
    line_examples: dict[str, str] = {}
    for s in sections[:400]:
        for p in s.paragraphs[:4] + s.paragraphs[-4:]:
            if 6 <= len(p) <= 180:
                norm = _normalize_line_for_freq(p)
                if norm not in existing_rule_patterns:
                    line_counts[norm] += 1
                    line_examples.setdefault(norm, p[:140])
    top_recurring = [
        {"count": c, "sample": line_examples[k]} for k, c in line_counts.most_common(12) if c >= 3
    ]

    snapshot = {
        "total_sections": len(sections),
        "already_skipped_indices": sorted(skipped_indices)[:30],
        "first_sections": head_items,
        "last_sections": tail_items,
        "recurring_boundary_lines": top_recurring,
        "candidate_unusual_titles": unusual_titles,
    }

    system_prompt = (
        "You are an audiobook manuscript pre-flight inspector. Return STRICT JSON only (no markdown). "
        "Given a compact structural snapshot of a novel, identify ONLY unambiguous non-story junk or broken titles. "
        "NEVER propose removing story dialogue or narration. Output schema:\n"
        "{\n"
        '  "summary": "1-sentence assessment of book cleanliness",\n'
        '  "extra_skip_indices": [int],\n'
        '  "extra_boilerplate_regexes": [{"label": "string", "regex": "string"}],\n'
        '  "title_fixes": [{"section_index": int, "fixed_title": "string", "reason": "string"}]\n'
        "}"
    )

    from app.services.llm_client import StructuredLLMClient

    base_url = (
        (getattr(settings, "DEEPSEEK_BASE_URL", None) or "https://api.deepseek.com")
        .strip()
        .rstrip("/")
    )
    if base_url.endswith("/chat/completions"):
        api_url = base_url
    elif base_url.endswith(("/v1", "/v2", "/openai")):
        api_url = f"{base_url}/chat/completions"
    else:
        api_url = f"{base_url}/v1/chat/completions"
    model_name = StructuredLLMClient.resolve_model_name(
        base_url, settings.DEEPSEEK_MODEL or "deepseek-chat"
    )
    request_body: dict[str, Any] = {
        "model": model_name,
        "temperature": 0.1,
        "max_tokens": 1200,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": json.dumps(snapshot, ensure_ascii=False)},
        ],
    }
    base_l = base_url.lower()
    model_l = model_name.lower()
    if settings.DEEPSEEK_DISABLE_THINKING:
        if "googleapis.com" in base_l and "gemini-2.5" in model_l and "pro" not in model_l:
            request_body["reasoning_effort"] = "none"
        elif (
            "modelarts" in base_l
            or "v4" in model_l
            or "r1" in model_l
            or "reasoner" in model_l
            or "thinking" in model_l
        ):
            request_body["thinking"] = {"type": "disabled"}

    max_attempts = max(1, int(settings.LLM_MAX_NETWORK_ATTEMPTS))
    last_err: str | None = None
    for attempt in range(1, max_attempts + 1):
        try:
            async with httpx.AsyncClient(timeout=35.0) as client:
                resp = await client.post(
                    api_url,
                    headers={
                        "Authorization": f"Bearer {api_key}",
                        "Content-Type": "application/json",
                    },
                    json=request_body,
                )
            if resp.status_code >= 500 or resp.status_code == 429:
                last_err = f"HTTP {resp.status_code}"
                if attempt < max_attempts:
                    await asyncio.sleep(1.5)
                    continue
                break
            if 400 <= resp.status_code < 500:
                last_err = f"HTTP {resp.status_code}"
                break
            resp.raise_for_status()
            content = resp.json()["choices"][0]["message"]["content"] or "{}"
            content = re.sub(r"^```(?:json)?\s*|\s*```$", "", content.strip())
            parsed = json.loads(content)
            if isinstance(parsed, dict):
                return (
                    "completed",
                    str(parsed.get("summary") or "AI pre-flight inspection completed.").strip()[
                        :280
                    ],
                    None,
                    False,
                    parsed,
                )
        except httpx.TimeoutException as exc:
            last_err = str(exc)[:180] or "timeout"
            break
        except Exception as exc:
            last_err = str(exc)[:180]
            if attempt < max_attempts:
                await asyncio.sleep(1.5)
                continue

    logger.warning("Pre-flight AI diagnosis fell back to deterministic scan: %s", last_err)
    return (
        "fallback",
        None,
        f"AI diagnosis temporarily unavailable ({last_err or 'timeout'}). Deterministic scan is ready — you can apply now or retry AI.",
        True,
        {},
    )


class ManuscriptPreflightService:
    @classmethod
    async def analyze_bytes(
        cls,
        data: bytes,
        filename: str,
        attachment_id: str,
        *,
        run_ai_diagnosis: bool = True,
        progress_cb: ProgressCallback | None = None,
        cancel_check: CancelCheck | None = None,
    ) -> PreflightReportResponse:
        """Run fast deterministic scan + optional AI diagnosis on raw manuscript bytes."""
        sections, source_format, detected_encoding = await asyncio.to_thread(
            extract_structured_sections,
            data,
            filename,
            progress_cb=progress_cb,
            cancel_check=cancel_check,
            progress_start=10,
            progress_end=45,
        )

        if cancel_check and cancel_check():
            raise PreflightCancelledError("Pre-flight job cancelled by user.")
        if progress_cb:
            progress_cb(
                48,
                "scanning_structure",
                f"Analyzing {len(sections):,} chapters for front/back matter & duplicates…",
                0,
                len(sections),
            )

        total_words = sum(s.word_count for s in sections)
        warnings: list[str] = []
        if total_words < 100:
            warnings.append(
                "Manuscript has fewer than 100 words — verify the uploaded file is complete."
            )

        # 1. Front/Back matter & non-chapter detection
        skipped_sections: list[PreflightSkippedSectionItem] = []
        skipped_indices: set[int] = set()

        first_real_idx = 0
        for s in sections:
            is_ch = bool(
                s.chapter_number is not None or _CHAPTER_HEADING_RE.match(s.title.strip())
            ) and not _FRONT_BACK_TITLE_RE.match(s.title.strip())
            if is_ch and s.word_count >= 40:
                first_real_idx = s.index
                break

        for s in sections:
            reason: str | None = None
            category: str = "front_matter"
            if s.word_count == 0:
                reason = "Empty / image-only page"
                category = "empty"
            elif s.source_hint and _EPUB_SKIP_FILENAME_RE.search(s.source_hint):
                reason = f"Non-chapter file ({Path(s.source_hint).name})"
                category = "front_matter" if s.index <= first_real_idx else "back_matter"
            elif _FRONT_BACK_TITLE_RE.match(s.title.strip()):
                reason = f"Front/back matter heading ('{s.title[:48]}')"
                category = "front_matter" if s.index <= first_real_idx else "back_matter"
            elif (
                s.word_count <= 20
                and s.chapter_number is None
                and _DIVIDER_TITLE_RE.match(s.title.strip())
            ):
                reason = f"Volume / part divider page ('{s.title[:48]}')"
                category = "empty"
            elif s.index < first_real_idx and s.word_count < 1200:
                reason = "Appears before Chapter 1 / Prologue"
                category = "front_matter"
            elif (
                len(sections) > 5
                and s.index >= len(sections) - 2
                and s.chapter_number is None
                and s.word_count < 400
                and not _CHAPTER_HEADING_RE.match(s.title.strip())
            ):
                reason = "Trailing non-chapter / afterword page"
                category = "back_matter"

            if reason:
                skipped_indices.add(s.index)
                skipped_sections.append(
                    PreflightSkippedSectionItem(
                        section_index=s.index,
                        title=s.title[:120],
                        reason=reason,
                        word_count=s.word_count,
                        preview=s.preview,
                        category=category,  # type: ignore[arg-type]
                        enabled=True,
                    )
                )

        # 2. Duplicate chapter detection
        duplicate_chapters: list[PreflightDuplicateChapterItem] = []
        drop_dup_indices: set[int] = set()
        seen_by_num: dict[int, RawSection] = {}
        seen_by_hash: dict[str, RawSection] = {}

        for s in sections:
            if s.index in skipped_indices:
                continue
            body_sig_src = re.sub(r"\s+", " ", " ".join(s.paragraphs[:3])).strip().lower()[:500]
            body_hash = (
                hashlib.sha256(body_sig_src.encode("utf-8")).hexdigest()[:16]
                if len(body_sig_src) >= 80
                else None
            )

            if body_hash and body_hash in seen_by_hash:
                prev = seen_by_hash[body_hash]
                keep, drop = (prev, s) if prev.word_count >= s.word_count else (s, prev)
                if drop.index not in drop_dup_indices:
                    drop_dup_indices.add(drop.index)
                    duplicate_chapters.append(
                        PreflightDuplicateChapterItem(
                            drop_section_index=drop.index,
                            keep_section_index=keep.index,
                            chapter_number=drop.chapter_number,
                            drop_title=drop.title[:120],
                            keep_title=keep.title[:120],
                            drop_word_count=drop.word_count,
                            keep_word_count=keep.word_count,
                            reason="Identical opening text to another chapter",
                            enabled=True,
                        )
                    )
                continue
            if body_hash:
                seen_by_hash[body_hash] = s

            if s.chapter_number is not None:
                if s.chapter_number in seen_by_num:
                    prev = seen_by_num[s.chapter_number]
                    # Only flag duplicate chapter number if adjacent or very close (avoids multi-volume Ch 1 false positives)
                    if abs(s.index - prev.index) <= 5:
                        keep, drop = (prev, s) if prev.word_count >= s.word_count else (s, prev)
                        if drop.index not in drop_dup_indices:
                            drop_dup_indices.add(drop.index)
                            seen_by_num[s.chapter_number] = keep
                            duplicate_chapters.append(
                                PreflightDuplicateChapterItem(
                                    drop_section_index=drop.index,
                                    keep_section_index=keep.index,
                                    chapter_number=s.chapter_number,
                                    drop_title=drop.title[:120],
                                    keep_title=keep.title[:120],
                                    drop_word_count=drop.word_count,
                                    keep_word_count=keep.word_count,
                                    reason=f"Duplicate Chapter {s.chapter_number} (keeping longer version)",
                                    enabled=True,
                                )
                            )
                else:
                    seen_by_num[s.chapter_number] = s

        # 3. Boilerplate, in-body heading duplicates, footnotes, URLs, wall-of-text & broken titles
        active_sections = [
            s
            for s in sections
            if s.index not in skipped_indices and s.index not in drop_dup_indices
        ]

        bp_known_hits: dict[str, list[str]] = defaultdict(list)
        bp_known_counts: Counter[str] = Counter()
        line_chapter_presence: dict[str, set[int]] = defaultdict(set)
        line_total_counts: Counter[str] = Counter()
        line_samples: dict[str, list[str]] = defaultdict(list)

        in_body_dup_count = 0
        footnotes_count = 0
        urls_count = 0
        wall_of_text_count = 0
        reflow_preview: PreflightReflowPreview | None = None
        title_fixes: list[PreflightTitleFixItem] = []

        total_lines_scanned = 0
        total_active = len(active_sections)
        scan_step = max(1, total_active // 35)
        for act_idx, s in enumerate(active_sections):
            if act_idx % scan_step == 0 or act_idx == total_active - 1:
                if cancel_check and cancel_check():
                    raise PreflightCancelledError("Pre-flight job cancelled by user.")
                if progress_cb:
                    pct = 50 + int(round(((act_idx + 1) / float(max(1, total_active))) * 30))
                    progress_cb(
                        pct,
                        "scanning_structure",
                        f"Scanning boilerplate, footnotes & wall-of-text ({act_idx + 1:,} / {total_active:,})…",
                        act_idx + 1,
                        total_active,
                    )
            # Check broken titles
            t_fix = _propose_deterministic_title_fix(s.title)
            if t_fix:
                title_fixes.append(
                    PreflightTitleFixItem(
                        section_index=s.index,
                        original_title=s.title,
                        fixed_title=t_fix[0],
                        reason=t_fix[1],
                        source="deterministic",
                        enabled=True,
                    )
                )

            # Check wall-of-text
            if _is_wall_of_text_section(s):
                wall_of_text_count += 1
                if reflow_preview is None:
                    longest = max(s.paragraphs, key=len, default="")
                    reflowed = reflow_wall_of_text_paragraph(longest)
                    if len(reflowed) > 1:
                        reflow_preview = PreflightReflowPreview(
                            chapter_title=s.title[:120],
                            before_snippet=longest[:480] + ("…" if len(longest) > 480 else ""),
                            after_snippet="\n\n".join(reflowed[:3])[:560] + "…",
                            before_paragraph_count=len(s.paragraphs),
                            after_paragraph_count=len(s.paragraphs) - 1 + len(reflowed),
                        )

            # Check duplicate in-body heading in first 5 paragraphs (covers book-title headers before chapter heading)
            for p in s.paragraphs[:5]:
                if _is_duplicate_in_body_heading(p, s.title):
                    in_body_dup_count += 1
                    break

            for p in s.paragraphs:
                total_lines_scanned += 1
                fn_hits = _INLINE_NUMERIC_FOOTNOTE_RE.findall(p)
                if fn_hits:
                    footnotes_count += len(fn_hits)
                url_hits = _STRAY_URL_RE.findall(p)
                if url_hits:
                    urls_count += len(url_hits)

                if len(p) <= 240:
                    matched_known = False
                    for rid, _label, pat in _KNOWN_BOILERPLATE_PATTERNS:
                        if pat.search(p):
                            bp_known_counts[rid] += 1
                            if len(bp_known_hits[rid]) < 3 and p not in bp_known_hits[rid]:
                                bp_known_hits[rid].append(p[:160])
                            matched_known = True
                            break
                    if not matched_known and not _SEPARATOR_LINE_RE.match(p):
                        # Ignore short dialogue lines so we never flag "Yes." or "What?"
                        if not p.startswith(('"', "“", "'", "‘")) and len(p) >= 12:
                            norm = _normalize_line_for_freq(p)
                            line_chapter_presence[norm].add(s.index)
                            line_total_counts[norm] += 1
                            if len(line_samples[norm]) < 3 and p not in line_samples[norm]:
                                line_samples[norm].append(p[:160])

        boilerplate_rules: list[PreflightBoilerplateRule] = []
        existing_patterns: set[str] = set()

        for rid, label, pat in _KNOWN_BOILERPLATE_PATTERNS:
            cnt = bp_known_counts.get(rid, 0)
            if cnt > 0:
                existing_patterns.add(pat.pattern)
                boilerplate_rules.append(
                    PreflightBoilerplateRule(
                        rule_id=rid,
                        label=label,
                        pattern_type="regex",
                        pattern=pat.pattern,
                        match_count=cnt,
                        sample_lines=bp_known_hits[rid],
                        source="deterministic",
                        enabled=True,
                    )
                )

        # Cross-chapter repeated boilerplate lines (must appear in >= 3 distinct chapters, < 20% of all lines)
        min_ch_repeat = 3 if len(active_sections) >= 5 else 2
        for idx_r, (norm_line, ch_set) in enumerate(
            sorted(line_chapter_presence.items(), key=lambda kv: -len(kv[1]))
        ):
            if len(ch_set) < min_ch_repeat:
                break
            total_hits = line_total_counts[norm_line]
            if total_lines_scanned > 0 and (total_hits / float(total_lines_scanned)) > 0.20:
                continue
            existing_patterns.add(norm_line)
            boilerplate_rules.append(
                PreflightBoilerplateRule(
                    rule_id=f"bp_repeat_{idx_r}",
                    label=f"Repeated line across {len(ch_set)} chapters",
                    pattern_type="exact_normalized",
                    pattern=norm_line,
                    match_count=total_hits,
                    sample_lines=line_samples[norm_line],
                    source="deterministic",
                    enabled=True,
                )
            )
            if len(boilerplate_rules) >= 20:
                break

        # 4. Optional fast AI diagnosis on compact snapshot (never blocks or fails)
        ai_status = "skipped"
        ai_summary: str | None = None
        ai_warning: str | None = None
        ai_retryable = False

        if run_ai_diagnosis:
            if cancel_check and cancel_check():
                raise PreflightCancelledError("Pre-flight job cancelled by user.")
            if progress_cb:
                progress_cb(
                    84,
                    "ai_diagnosis",
                    "Running fast AI structural inspection on compact book summary…",
                    total_active,
                    total_active,
                )
            (
                ai_status,
                ai_summary,
                ai_warning,
                ai_retryable,
                ai_payload,
            ) = await _run_ai_diagnosis_on_snapshot(sections, skipped_indices, existing_patterns)
            if ai_status == "completed" and ai_payload:
                # Merge AI extra_skip_indices safely
                sec_by_idx = {s.index: s for s in sections}
                for s_idx in ai_payload.get("extra_skip_indices") or []:
                    if (
                        isinstance(s_idx, int)
                        and s_idx in sec_by_idx
                        and s_idx not in skipped_indices
                        and sec_by_idx[s_idx].word_count < 1500
                    ):
                        s = sec_by_idx[s_idx]
                        skipped_indices.add(s_idx)
                        skipped_sections.append(
                            PreflightSkippedSectionItem(
                                section_index=s_idx,
                                title=s.title[:120],
                                reason="AI flagged as non-chapter front/back matter",
                                word_count=s.word_count,
                                preview=s.preview,
                                category="front_matter"
                                if s_idx < len(sections) // 2
                                else "back_matter",
                                enabled=True,
                            )
                        )

                # Merge AI title fixes safely
                existing_fix_indices = {f.section_index for f in title_fixes}
                for tf in ai_payload.get("title_fixes") or []:
                    if not isinstance(tf, dict):
                        continue
                    s_idx = tf.get("section_index")
                    fixed = str(tf.get("fixed_title") or "").strip()
                    reason = str(tf.get("reason") or "AI repaired title").strip()[:120]
                    if (
                        isinstance(s_idx, int)
                        and s_idx in sec_by_idx
                        and s_idx not in existing_fix_indices
                        and fixed
                        and fixed != sec_by_idx[s_idx].title
                        and len(fixed) <= 180
                    ):
                        existing_fix_indices.add(s_idx)
                        title_fixes.append(
                            PreflightTitleFixItem(
                                section_index=s_idx,
                                original_title=sec_by_idx[s_idx].title,
                                fixed_title=fixed,
                                reason=reason,
                                source="ai",
                                enabled=True,
                            )
                        )

                # Merge AI boilerplate regexes with strict safety validation
                for b_i, b_item in enumerate(ai_payload.get("extra_boilerplate_regexes") or []):
                    if not isinstance(b_item, dict):
                        continue
                    raw_rx = str(b_item.get("regex") or "").strip()
                    label = str(b_item.get("label") or "AI-detected boilerplate").strip()[:100]
                    if len(raw_rx) < 6 or raw_rx in existing_patterns:
                        continue
                    try:
                        compiled = re.compile(raw_rx, flags=re.IGNORECASE)
                    except re.error:
                        continue
                    hits: list[str] = []
                    hit_cnt = 0
                    for s in active_sections:
                        for p in s.paragraphs:
                            if len(p) <= 240 and compiled.search(p):
                                hit_cnt += 1
                                if len(hits) < 3 and p not in hits:
                                    hits.append(p[:160])
                    # Safety rail: reject overly-broad AI regexes (>15% of all lines) or 0 hits
                    if hit_cnt > 0 and (
                        total_lines_scanned == 0 or (hit_cnt / float(total_lines_scanned)) <= 0.15
                    ):
                        existing_patterns.add(raw_rx)
                        boilerplate_rules.append(
                            PreflightBoilerplateRule(
                                rule_id=f"bp_ai_{b_i}",
                                label=label,
                                pattern_type="regex",
                                pattern=raw_rx,
                                match_count=hit_cnt,
                                sample_lines=hits,
                                source="ai",
                                enabled=True,
                            )
                        )

        final_sections = [
            s
            for s in sections
            if s.index not in skipped_indices and s.index not in drop_dup_indices
        ]
        first_ch_title = final_sections[0].title[:120] if final_sections else None
        last_ch_title = final_sections[-1].title[:120] if final_sections else None

        stats = PreflightStats(
            source_format=source_format,
            detected_encoding=detected_encoding,
            total_raw_sections=len(sections),
            estimated_final_chapters=len(final_sections),
            total_words=total_words,
            first_chapter_title=first_ch_title,
            last_chapter_title=last_ch_title,
            skipped_sections_count=len(skipped_sections),
            boilerplate_matches_count=sum(r.match_count for r in boilerplate_rules),
            duplicate_chapters_count=len(duplicate_chapters),
            duplicate_in_body_headings_count=in_body_dup_count,
            title_fixes_count=len(title_fixes),
            inline_footnotes_count=footnotes_count,
            stray_urls_count=urls_count,
            wall_of_text_chapters_count=wall_of_text_count,
        )

        default_plan = PreflightCleanupPlan(
            skip_section_indices=sorted(skipped_indices),
            enabled_boilerplate_rule_ids=[r.rule_id for r in boilerplate_rules if r.enabled],
            boilerplate_rules=boilerplate_rules,
            drop_duplicate_indices=sorted(drop_dup_indices),
            title_fixes=title_fixes,
            strip_duplicate_in_body_headings=True,
            strip_inline_footnotes=True,
            strip_stray_urls=True,
            reflow_wall_of_text=wall_of_text_count > 0,
            normalize_chapter_headings=True,
        )

        return PreflightReportResponse(
            attachment_id=attachment_id,
            filename=filename,
            stats=stats,
            skipped_sections=skipped_sections,
            boilerplate_rules=boilerplate_rules,
            duplicate_chapters=duplicate_chapters,
            title_fixes=title_fixes,
            reflow_preview=reflow_preview,
            ai_status=ai_status,  # type: ignore[arg-type]
            ai_summary=ai_summary,
            ai_warning=ai_warning,
            ai_retryable=ai_retryable,
            warnings=warnings,
            default_plan=default_plan,
        )

    @classmethod
    def apply_plan_to_bytes(
        cls,
        data: bytes,
        filename: str,
        plan: PreflightCleanupPlan,
        *,
        progress_cb: ProgressCallback | None = None,
        cancel_check: CancelCheck | None = None,
    ) -> tuple[str, PreflightApplyMetrics, list[str]]:
        """Deterministically apply the user-approved cleanup plan to raw bytes.

        Returns `(cleaned_txt_str, metrics, warnings)`.
        """
        sections, _fmt, _enc = extract_structured_sections(
            data,
            filename,
            progress_cb=progress_cb,
            cancel_check=cancel_check,
            progress_start=10,
            progress_end=35,
        )

        skip_set = set(plan.skip_section_indices)
        dup_set = set(plan.drop_duplicate_indices)
        enabled_rule_ids = set(plan.enabled_boilerplate_rule_ids)

        exact_bp_patterns: set[str] = set()
        regex_bp_patterns: list[re.Pattern[str]] = []
        for rule in plan.boilerplate_rules:
            if rule.rule_id not in enabled_rule_ids and not rule.enabled:
                continue
            if enabled_rule_ids and rule.rule_id not in enabled_rule_ids:
                continue
            if rule.pattern_type == "exact_normalized":
                exact_bp_patterns.add(rule.pattern)
            else:
                try:
                    regex_bp_patterns.append(re.compile(rule.pattern, flags=re.IGNORECASE))
                except re.error:
                    continue

        title_fix_map: dict[int, str] = {
            tf.section_index: tf.fixed_title.strip()
            for tf in plan.title_fixes
            if tf.enabled and tf.fixed_title.strip()
        }

        kept_raw = [s for s in sections if s.index not in skip_set and s.index not in dup_set]
        if not kept_raw:
            raise ValidationError(
                "Cleanup plan skipped all sections — uncheck at least one section so the manuscript is not empty."
            )

        original_body_words = sum(s.word_count for s in kept_raw)

        bp_removed = 0
        in_body_stripped = 0
        footnotes_stripped = 0
        urls_stripped = 0
        reflowed_chapters = 0
        titles_fixed = 0

        rendered_chapters: list[str] = []
        cleaned_body_words = 0
        total_kept = len(kept_raw)
        apply_step = max(1, total_kept // 40)

        for out_idx, s in enumerate(kept_raw, start=1):
            if (out_idx - 1) % apply_step == 0 or out_idx == total_kept:
                if cancel_check and cancel_check():
                    raise PreflightCancelledError("Pre-flight cleanup cancelled by user.")
                if progress_cb:
                    pct = 35 + int(round((out_idx / float(max(1, total_kept))) * 50))
                    progress_cb(
                        pct,
                        "applying_cleanup",
                        f"Cleaning & reflowing chapters ({out_idx:,} / {total_kept:,})…",
                        out_idx,
                        total_kept,
                    )
            title = s.title.strip()
            if s.index in title_fix_map:
                title = title_fix_map[s.index]
                titles_fixed += 1

            if plan.normalize_chapter_headings:
                title = _END_PREFIX_RE.sub("", title).strip()
                title = _STRIP_VOLUME_PREFIX_RE.sub("", title).strip()
                title = re.sub(r"\s+", " ", title)
                m_dc = _DOUBLE_COLON_RE.match(title)
                if m_dc and (": :" in title or "::" in title):
                    title = f"{m_dc.group(1)}: {m_dc.group(2).strip()}"
                if not _CHAPTER_HEADING_RE.match(title):
                    title = f"Chapter {out_idx}: {title}" if title else f"Chapter {out_idx}"

            out_paras: list[str] = []
            did_reflow_this_chapter = False

            for p_idx, raw_p in enumerate(s.paragraphs):
                p = _normalize_text_basic(raw_p).strip()
                if not p or _SEPARATOR_LINE_RE.match(p):
                    continue

                # Duplicate in-body heading in first 5 lines (also promote richer subtitle over bare 'Chapter N')
                if (
                    plan.strip_duplicate_in_body_headings
                    and p_idx < 5
                    and len(out_paras) == 0
                    and _is_duplicate_in_body_heading(p, title)
                ):
                    if s.index not in title_fix_map:
                        title = _prefer_richer_heading(title, p)
                    in_body_stripped += 1
                    continue

                # Boilerplate filter
                if len(p) <= 240:
                    norm_p = _normalize_line_for_freq(p)
                    if norm_p in exact_bp_patterns or any(rx.search(p) for rx in regex_bp_patterns):
                        bp_removed += 1
                        continue

                # Inline numeric footnotes
                if plan.strip_inline_footnotes:
                    p, n_fn = _INLINE_NUMERIC_FOOTNOTE_RE.subn("", p)
                    footnotes_stripped += n_fn

                # Stray URLs
                if plan.strip_stray_urls:
                    p, n_url = _STRAY_URL_RE.subn("", p)
                    urls_stripped += n_url

                p = re.sub(r"[ \t]{2,}", " ", p).strip()
                if not p:
                    continue

                # Wall-of-text safe reflow
                if plan.reflow_wall_of_text and len(p) >= WALL_OF_TEXT_PARA_CHARS:
                    parts = reflow_wall_of_text_paragraph(p)
                    if len(parts) > 1:
                        did_reflow_this_chapter = True
                    out_paras.extend(parts)
                else:
                    out_paras.append(p)

            if did_reflow_this_chapter:
                reflowed_chapters += 1

            # Avoid emitting empty orphan chapter headings after boilerplate/heading stripping
            if not out_paras:
                continue

            cleaned_body_words += sum(len(p.split()) for p in out_paras)
            body = "\n\n".join(out_paras)
            rendered_chapters.append(f"{title}\n\n{body}")

        cleaned_txt = "\n\n\n".join(rendered_chapters).strip() + "\n"
        retention = round(cleaned_body_words / float(max(1, original_body_words)), 4)

        warnings: list[str] = []
        if retention < 0.85:
            warnings.append(
                f"Word retention is {retention:.0%} ({cleaned_body_words:,} of {original_body_words:,} words kept). "
                "Review boilerplate rules or use Rollback to Original if too much text was removed."
            )

        metrics = PreflightApplyMetrics(
            chapters_written=len(rendered_chapters),
            sections_skipped=len(skip_set),
            duplicates_removed=len(dup_set),
            boilerplate_lines_removed=bp_removed,
            in_body_headings_stripped=in_body_stripped,
            footnotes_stripped=footnotes_stripped,
            urls_stripped=urls_stripped,
            wall_of_text_chapters_reflowed=reflowed_chapters,
            titles_fixed=titles_fixed,
            original_body_words=original_body_words,
            cleaned_body_words=cleaned_body_words,
            word_retention_ratio=retention,
        )
        return cleaned_txt, metrics, warnings
