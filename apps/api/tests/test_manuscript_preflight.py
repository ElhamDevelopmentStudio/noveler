"""Comprehensive tests for the Manuscript Pre-Flight Studio (edge cases, reflow, guards, apply)."""

from __future__ import annotations

import io
import zipfile

import pytest
from app.services.manuscript_preflight import (
    ManuscriptPreflightService,
    extract_structured_sections,
    reflow_wall_of_text_paragraph,
)
from novelova_core.exceptions import ValidationError


def _make_sample_epub(*, drm: bool = False) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("mimetype", "application/epub+zip")
        if drm:
            zf.writestr(
                "META-INF/encryption.xml",
                "<encryption><CipherReference URI='OEBPS/ch1.xhtml'/></encryption>",
            )
        zf.writestr(
            "OEBPS/content.opf",
            """<?xml version="1.0" encoding="utf-8"?>
            <package xmlns="http://www.idpf.org/2007/opf">
              <manifest>
                <item id="cov" href="cover.xhtml" media-type="application/xhtml+xml"/>
                <item id="toc" href="toc.xhtml" media-type="application/xhtml+xml"/>
                <item id="c1" href="ch1.xhtml" media-type="application/xhtml+xml"/>
                <item id="c2" href="ch2.xhtml" media-type="application/xhtml+xml"/>
              </manifest>
              <spine>
                <itemref idref="cov"/>
                <itemref idref="toc"/>
                <itemref idref="c1"/>
                <itemref idref="c2"/>
              </spine>
            </package>""",
        )
        zf.writestr("OEBPS/cover.xhtml", "<html><body><img src='cover.jpg'/></body></html>")
        zf.writestr(
            "OEBPS/toc.xhtml",
            "<html><body><h1>Table of Contents</h1><p>Chapter 1</p></body></html>",
        )
        zf.writestr(
            "OEBPS/ch1.xhtml",
            "<html><body><h1>Chapter 1: : Settlemen</h1>"
            "<p>Chapter 1: : Settlemen</p>"
            "<p>Translator: Atlas Studios</p>"
            "<p>Han Li woke up in the quiet village.<sup>1</sup> [1] He looked around carefully and saw his brother sleeping peacefully beside the earthen wall while morning mist drifted past the thatch roof.</p>"
            "<p>Read latest chapters at freewebnovel.com</p>"
            "</body></html>",
        )
        zf.writestr(
            "OEBPS/ch2.xhtml",
            "<html><body><h1>Chapter 2: The Forest</h1>"
            "<p>Chapter 2: The Forest</p>"
            "<p>Translator: Atlas Studios</p>"
            "<p>The forest path wound steeply upward into the misty mountain ridge where medicinal herbs grew in the shade of ancient pines.</p>"
            "<p>Read latest chapters at freewebnovel.com</p>"
            "</body></html>",
        )
    return buf.getvalue()


def _make_sample_zip_chapters() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("__MACOSX/._ch1.txt", b"junk")
        zf.writestr("ch_10.txt", "Chapter 10: Finale\n\nThey reached the summit at dawn.")
        zf.writestr("ch_2.txt", "Chapter 2: Road\n\nThey walked along the stony road.")
        zf.writestr("ch_1.txt", "Chapter 1: Start\n\nIt began on a cold winter night.")
    return buf.getvalue()


def test_wall_of_text_reflow_preserves_100_percent_words_and_splits_dialogue():
    wall = (
        "Second Fool opened his eyes and stared at the mud and thatch roof over his head. "
        "The quilt covering his body was a deep yellow color and had a musty smell. "
        "Next to him lay his second brother, Han Zhu, who appeared to be in a deep slumber. "
        "Five feet from the bed was an earthen wall that had suffered from numerous cracks due to the passage of time. "
        "Second Fool slowly closed his eyes, trying to force himself to sleep so he could gather firewood in the mountains. "
        "When he was born, his parents had offered two pieces of cornbread to the village's Elder Zhang in exchange for a name. "
        "Setting down the firewood in a corner outside of the house, he went to the front of the house to greet his Third Uncle. "
        "“Third Uncle, Han Li greets you.” After doing so, he obediently stood to the side and listened to his Third Uncle chat with his parents. "
        "Third Uncle beamed as he opened his mouth, praising his nephew warmly in front of everyone. "
        "“What a sensible child!” After complimenting Han Li, he turned his attention back to Han Li's parents and explained the reason for his visit. "
        "It turned out his Third Uncle's restaurant had the backing of the Seven Mysteries Sect in the nearby city. "
        "Not too long ago, Third Uncle had been officially recognized as an outer disciple of the sect and could recommend one child for the examination."
    )
    assert len(wall) >= 1200
    reflowed = reflow_wall_of_text_paragraph(wall)
    assert len(reflowed) >= 3
    # Verify dialogue lines broke onto their own paragraphs
    assert any(p.startswith("“Third Uncle, Han Li greets you.”") for p in reflowed)
    assert any(p.startswith("“What a sensible child!”") for p in reflowed)
    # Strict 100% word preservation
    assert " ".join(reflowed).split() == wall.split()


@pytest.mark.asyncio
async def test_epub_preflight_skips_front_matter_strips_boilerplate_and_fixes_titles():
    epub_bytes = _make_sample_epub()
    report = await ManuscriptPreflightService.analyze_bytes(
        epub_bytes,
        "test_novel.epub",
        attachment_id="att-1",
        run_ai_diagnosis=False,
    )

    assert report.stats.source_format == "EPUB"
    assert report.stats.skipped_sections_count == 2  # cover + TOC
    assert report.stats.estimated_final_chapters == 2
    assert report.stats.inline_footnotes_count >= 1
    assert report.stats.duplicate_in_body_headings_count == 2
    assert any(tf.fixed_title == "Chapter 1: Settlement" for tf in report.title_fixes)
    assert any(r.rule_id == "bp_translator_credits" for r in report.boilerplate_rules)
    assert any(r.rule_id == "bp_site_watermark" for r in report.boilerplate_rules)

    cleaned_txt, metrics, _warnings = ManuscriptPreflightService.apply_plan_to_bytes(
        epub_bytes,
        "test_novel.epub",
        report.default_plan,
    )
    assert metrics.chapters_written == 2
    assert metrics.sections_skipped == 2
    assert metrics.boilerplate_lines_removed >= 4
    assert metrics.footnotes_stripped >= 1
    assert "Table of Contents" not in cleaned_txt
    assert "Translator: Atlas Studios" not in cleaned_txt
    assert "freewebnovel.com" not in cleaned_txt
    assert "[1]" not in cleaned_txt
    assert "Chapter 1: Settlement" in cleaned_txt
    assert "Han Li woke up in the quiet village." in cleaned_txt


def test_drm_epub_raises_clear_validation_error():
    drm_epub = _make_sample_epub(drm=True)
    with pytest.raises(ValidationError, match="DRM-encrypted"):
        extract_structured_sections(drm_epub, "locked.epub")


def test_zip_chapters_natural_sort_and_macosx_skip():
    zbytes = _make_sample_zip_chapters()
    sections, fmt, _enc = extract_structured_sections(zbytes, "chapters.zip")
    assert fmt == "ZIP"
    assert [s.chapter_number for s in sections] == [1, 2, 10]


@pytest.mark.asyncio
async def test_preflight_preserves_ssml_and_litrpg_brackets_while_stripping_footnotes():
    raw = (
        b"Chapter 1: Awakening\n\n"
        b"The seal broke. [1] [pause 600ms] [Level Up!] You gained 5 agility. [2]\n"
        b"[laugh] That actually worked!"
    )

    report = await ManuscriptPreflightService.analyze_bytes(
        raw, "litrpg.txt", attachment_id="att-2", run_ai_diagnosis=False
    )
    assert report.stats.inline_footnotes_count == 2

    cleaned, metrics, _ = ManuscriptPreflightService.apply_plan_to_bytes(
        raw, "litrpg.txt", report.default_plan
    )
    assert "[1]" not in cleaned and "[2]" not in cleaned
    assert "[pause 600ms]" in cleaned
    assert "[Level Up!]" in cleaned
    assert "[laugh]" in cleaned
    assert metrics.footnotes_stripped == 2


@pytest.mark.asyncio
async def test_preflight_ai_diagnosis_uses_deepseek_base_url_and_gracefully_falls_back(monkeypatch):
    import httpx
    from app.core.config import settings

    monkeypatch.setattr(settings, "DEEPSEEK_API_KEY", "test-key")
    monkeypatch.setattr(settings, "DEEPSEEK_BASE_URL", "https://api.deepseek.com")

    called_urls: list[str] = []

    async def mock_post(self, url, **kwargs):
        called_urls.append(str(url))

        class MockResp:
            status_code = 200

            def raise_for_status(self):
                pass

            def json(self):
                return {
                    "choices": [
                        {
                            "message": {
                                "content": '{"summary": "Clean book", "extra_skip_indices": [], "extra_boilerplate_regexes": [], "title_fixes": []}'
                            }
                        }
                    ]
                }

        return MockResp()

    monkeypatch.setattr(httpx.AsyncClient, "post", mock_post)

    raw = b"Chapter 1: Dawn\n\nThe sun rose over the eastern ridge."
    report = await ManuscriptPreflightService.analyze_bytes(
        raw, "dawn.txt", attachment_id="att-ai", run_ai_diagnosis=True
    )
    assert report.ai_status == "completed"
    assert report.ai_summary == "Clean book"
    assert called_urls == ["https://api.deepseek.com/v1/chat/completions"]


def test_epub_url_encoded_and_relative_spine_hrefs_extract_all_chapters():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("mimetype", "application/epub+zip")
        zf.writestr(
            "OEBPS/Meta/content.opf",
            """<?xml version="1.0" encoding="utf-8"?>
            <package xmlns="http://www.idpf.org/opf">
              <manifest>
                <item id="c1" href="../Text/Chapter%201.xhtml" media-type="application/xhtml+xml"/>
                <item id="c2" href="../Text/Chapter%202.xhtml" media-type="application/xhtml+xml"/>
              </manifest>
              <spine>
                <itemref idref="c1"/>
                <itemref idref="c2"/>
              </spine>
            </package>""",
        )
        zf.writestr(
            "OEBPS/Text/Chapter 1.xhtml",
            "<html><body><h1>Chapter 1: Alpha</h1><p>First chapter body.</p></body></html>",
        )
        zf.writestr(
            "OEBPS/Text/Chapter 2.xhtml",
            "<html><body><h1>Chapter 2: Beta</h1><p>Second chapter body.</p></body></html>",
        )

    progress_events: list[int] = []
    sections, fmt, _ = extract_structured_sections(
        buf.getvalue(),
        "encoded.epub",
        progress_cb=lambda pct, *_args: progress_events.append(pct),
    )
    assert fmt == "EPUB"
    assert len(sections) == 2
    assert sections[0].title == "Chapter 1: Alpha"
    assert sections[1].title == "Chapter 2: Beta"
    assert len(progress_events) >= 1


@pytest.mark.asyncio
async def test_epub_strips_head_dedupes_in_body_headings_promotes_subtitles_and_skips_volume_dividers():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("mimetype", "application/epub+zip")
        zf.writestr(
            "EPUB/content.opf",
            """<?xml version="1.0" encoding="utf-8"?>
            <package xmlns="http://www.idpf.org/opf">
              <manifest>
                <item id="vol1" href="volume_1.xhtml" media-type="application/xhtml+xml"/>
                <item id="c1" href="chapter_1.xhtml" media-type="application/xhtml+xml"/>
                <item id="c2" href="chapter_2.xhtml" media-type="application/xhtml+xml"/>
                <item id="vol2" href="volume_2.xhtml" media-type="application/xhtml+xml"/>
                <item id="c3" href="chapter_3.xhtml" media-type="application/xhtml+xml"/>
              </manifest>
              <spine>
                <itemref idref="vol1"/>
                <itemref idref="c1"/>
                <itemref idref="c2"/>
                <itemref idref="vol2"/>
                <itemref idref="c3"/>
              </spine>
            </package>""",
        )
        zf.writestr(
            "EPUB/volume_1.xhtml",
            "<html><head><title>Volume 1</title></head><body><h1>Volume 1</h1><p>OceanofPDF.com</p></body></html>",
        )
        zf.writestr(
            "EPUB/chapter_1.xhtml",
            """<html><head><title>Chapter 1 - To The Empire’S Capital (1)</title></head><body>
            <h1>Chapter 1 - To The Empire’S Capital (1)</h1>
            <div>Chapter 1 – To the Empire’s Capital (1)<br/><br/>Most parents recommended high-ranking jobs.</div>
            <p>OceanofPDF.com</p></body></html>""",
        )
        zf.writestr(
            "EPUB/chapter_2.xhtml",
            """<html><head><title>Chapter 2</title></head><body>
            <h1>Chapter 2</h1>
            <div>ACADEMY’S UNDERCOVER PROFESSOR<br/><br/>Chapter 2 – Great Train Raid (1)<br/><br/>The foggy dust subsided.</div>
            <p>OceanofPDF.com</p></body></html>""",
        )
        zf.writestr(
            "EPUB/volume_2.xhtml",
            "<html><head><title>Volume 2</title></head><body><h1>Volume 2</h1><p>OceanofPDF.com</p></body></html>",
        )
        zf.writestr(
            "EPUB/chapter_3.xhtml",
            """<html><head><title>Chapter 3</title></head><body>
            <h1>Chapter 3</h1>
            <div>ACADEMY’S UNDERCOVER PROFESSOR<br/><br/>Chapter 3 – Cold Steel<br/><br/>Knights ran across the snowfield.</div>
            <p>OceanofPDF.com</p></body></html>""",
        )

    epub_bytes = buf.getvalue()
    report = await ManuscriptPreflightService.analyze_bytes(
        epub_bytes, "undercover.epub", attachment_id="att-ocean", run_ai_diagnosis=False
    )
    assert report.stats.estimated_final_chapters == 3
    assert report.stats.skipped_sections_count == 2  # Volume 1 & Volume 2 dividers
    assert report.stats.duplicate_in_body_headings_count == 3

    cleaned_txt, metrics, _warnings = ManuscriptPreflightService.apply_plan_to_bytes(
        epub_bytes, "undercover.epub", report.default_plan
    )
    assert metrics.chapters_written == 3
    assert metrics.in_body_headings_stripped == 3
    assert "OceanofPDF.com" not in cleaned_txt
    # Promoted richer subtitles & fixed scraper Title-Case "Empire’S" -> "Empire’s"
    assert "Chapter 1 – To the Empire’s Capital (1)" in cleaned_txt
    assert "Chapter 2 – Great Train Raid (1)" in cleaned_txt
    assert "Chapter 3 – Cold Steel" in cleaned_txt
    # Zero duplicate chapter headings in output
    assert cleaned_txt.count("Chapter 1") == 1
    assert cleaned_txt.count("Chapter 2") == 1
    assert cleaned_txt.count("Chapter 3") == 1


@pytest.mark.asyncio
async def test_preflight_detects_and_strips_volume_prefixed_chapters():
    txt = (
        "Vol 2. Chapter 1: It’s exploding. An incident is exploding (1)\n\n"
        "Cale gently closed his eyes and sighed deeply.\n\n"
        "Vol. 2 - Chapter 2: It’s exploding. An incident is exploding (2)\n\n"
        "The sky trembled as a brilliant light flashed.\n\n"
        "Volume 2, Chapter 3: The reason for remembering (1)\n\n"
        "Everyone looked up in stunned silence.\n"
    ).encode()

    report = await ManuscriptPreflightService.analyze_bytes(
        txt, "tcf_vol2.txt", attachment_id="att-vol2", run_ai_diagnosis=False
    )
    assert report.stats.estimated_final_chapters == 3

    cleaned_txt, metrics, _warnings = ManuscriptPreflightService.apply_plan_to_bytes(
        txt, "tcf_vol2.txt", report.default_plan
    )
    assert metrics.chapters_written == 3
    assert "Vol 2." not in cleaned_txt
    assert "Vol. 2" not in cleaned_txt
    assert "Volume 2," not in cleaned_txt
    assert "Chapter 1: It’s exploding. An incident is exploding (1)" in cleaned_txt
    assert "Chapter 2: It’s exploding. An incident is exploding (2)" in cleaned_txt
    assert "Chapter 3: The reason for remembering (1)" in cleaned_txt
