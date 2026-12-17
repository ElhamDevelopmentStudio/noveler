import io
import json
import zipfile
from pathlib import Path

import pytest
from app.core.config import settings
from app.db.session import get_session_factory
from app.models.chapter import ChapterModel, ScriptSegmentModel
from app.models.character import CharacterModel
from app.services.tagged_dataset_exporter import (
    ExportCancelledError,
    TaggedDatasetExporterService,
)
from fastapi.testclient import TestClient


def get_auth_headers(client: TestClient) -> dict[str, str]:
    login_resp = client.post(
        f"{settings.API_V1_STR}/auth/login",
        json={
            "email": settings.FIRST_USER_EMAIL,
            "password": settings.FIRST_USER_PASSWORD,
        },
    )
    token = login_resp.json()["data"]["access_token"]
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.asyncio
async def test_tagged_dataset_summary_and_export(client: TestClient):
    """Test getting tagged projects summary and exporting JSON/TXT dataset."""
    headers = get_auth_headers(client)

    # 1. Create a project with tagged chapters and script segments
    create_resp = client.post(
        f"{settings.API_V1_STR}/projects",
        headers=headers,
        json={
            "title": "Dataset Training Chronicles",
            "author": "FineTuner Master",
            "genre": "Fantasy",
            "language": "en",
        },
    )
    assert create_resp.status_code == 201
    project_id = create_resp.json()["data"]["id"]

    factory = get_session_factory()
    async with factory() as db:
        # Add character
        char = CharacterModel(
            project_id=project_id,
            name="Ed Rothstaylor",
            slug="ed-rothstaylor",
            gender="male",
            role_description="Protagonist",
            aliases=["Ed"],
            dialogue_count=10,
        )
        db.add(char)
        await db.flush()

        # Add a tagged chapter
        ch = ChapterModel(
            project_id=project_id,
            chapter_number=1,
            title="Prologue",
            order_index=1,
            word_count=500,
            status="tagged",
        )
        db.add(ch)
        await db.flush()

        # Add segments
        s1 = ScriptSegmentModel(
            chapter_id=ch.id,
            order_index=1,
            text="The sky was clear above the forest.",
            delivery_type="narration",
            is_dialogue=False,
            speaker="Narrator",
        )
        s2 = ScriptSegmentModel(
            chapter_id=ch.id,
            order_index=2,
            text="“Let us advance,” Ed whispered.",
            delivery_type="dialogue",
            is_dialogue=True,
            speaker="Ed Rothstaylor",
            speaker_gender="male",
            emotion="determined",
            raw_speaker_tag="Ed whispered",
            character_id=char.id,
        )
        db.add_all([s1, s2])
        await db.commit()

    # 2. Test Summary Endpoint
    summary_resp = client.get(
        f"{settings.API_V1_STR}/exports/tagged/summary",
        headers=headers,
    )
    assert summary_resp.status_code == 200
    summary_data = summary_resp.json()["data"]
    matched = next((p for p in summary_data if p["id"] == project_id), None)
    assert matched is not None
    assert matched["title"] == "Dataset Training Chronicles"
    assert matched["tagged_chapters_count"] >= 1
    assert matched["dialogue_segments_count"] >= 1

    # 3. Test JSON Export Download
    export_json_resp = client.post(
        f"{settings.API_V1_STR}/exports/tagged/download",
        headers=headers,
        json={"project_ids": [project_id], "format": "json"},
    )
    assert export_json_resp.status_code == 200
    assert export_json_resp.headers["content-type"] == "application/zip"

    with zipfile.ZipFile(io.BytesIO(export_json_resp.content), "r") as zf:
        namelist = zf.namelist()
        assert "dataset_manifest.json" in namelist
        assert "fine_tuning_train.jsonl" in namelist
        # Verify manifest
        manifest = json.loads(zf.read("dataset_manifest.json").decode("utf-8"))
        assert manifest["total_chapters"] >= 1
        assert manifest["total_dialogue_lines"] >= 1

    # 4. Test TXT Export Download
    export_txt_resp = client.post(
        f"{settings.API_V1_STR}/exports/tagged/download",
        headers=headers,
        json={"project_ids": [project_id], "format": "txt"},
    )
    assert export_txt_resp.status_code == 200
    assert export_txt_resp.headers["content-type"] == "application/zip"

    with zipfile.ZipFile(io.BytesIO(export_txt_resp.content), "r") as zf:
        namelist = zf.namelist()
        assert "dataset_manifest.txt" in namelist
        assert "all_tagged_dataset.txt" in namelist
        txt_content = zf.read("all_tagged_dataset.txt").decode("utf-8")
        assert "Ed Rothstaylor" in txt_content
        assert "“Let us advance,”" in txt_content

    # Cleanup
    client.delete(f"{settings.API_V1_STR}/projects/{project_id}", headers=headers)


@pytest.mark.asyncio
async def test_chunked_disk_streaming_export_and_cancellation(
    client: TestClient, tmp_path: Path
):
    """Verify keyset-paginated chunked streaming, sliding windows, cleanup, and cancellation."""
    headers = get_auth_headers(client)

    create_resp = client.post(
        f"{settings.API_V1_STR}/projects",
        headers=headers,
        json={
            "title": "Chunked Stream Saga",
            "author": "Stream Tester",
            "genre": "Sci-Fi",
            "language": "en",
        },
    )
    assert create_resp.status_code == 201
    project_id = create_resp.json()["data"]["id"]

    factory = get_session_factory()
    async with factory() as db:
        char = CharacterModel(
            project_id=project_id,
            name="Aria Vance",
            slug="aria-vance",
            gender="female",
            role_description="Captain",
            aliases=["Cap"],
            dialogue_count=50,
        )
        db.add(char)
        await db.flush()

        for ch_num in (1, 2):
            ch = ChapterModel(
                project_id=project_id,
                chapter_number=ch_num,
                title=f"Chapter {ch_num}",
                order_index=ch_num,
                word_count=1200,
                status="tagged",
            )
            db.add(ch)
            await db.flush()

            segs = []
            # 45 segments in ch 1 -> windows at [0:25], [20:45], [40:45] = 3 windows
            # Include a deliberate order_index tie (index 5 twice) to test keyset pagination safety
            count = 45 if ch_num == 1 else 12
            for idx in range(count):
                order_val = 5 if idx == 6 else idx
                is_dial = idx % 2 == 1
                segs.append(
                    ScriptSegmentModel(
                        chapter_id=ch.id,
                        order_index=order_val,
                        text=f"Ch{ch_num} line {idx}",
                        delivery_type="dialogue" if is_dial else "narration",
                        is_dialogue=is_dial,
                        speaker="Aria Vance" if is_dial else "Narrator",
                        speaker_gender="female" if is_dial else None,
                        emotion="calm" if is_dial else None,
                        character_id=char.id if is_dial else None,
                    )
                )
            db.add_all(segs)
        await db.commit()

    try:
        # 1. JSON chunked export with tiny page/chunk sizes (1 chapter/page, 7 segments/chunk)
        json_out_dir = tmp_path / "json_export"
        progress_events: list[tuple[float, str]] = []

        async def _record_progress(pct: float, step: str) -> None:
            progress_events.append((pct, step))

        result = await TaggedDatasetExporterService.export_tagged_dataset_to_file(
            output_dir=json_out_dir,
            project_ids=[project_id],
            export_format="json",
            session_factory=factory,
            progress_callback=_record_progress,
            chapter_page_size=1,
            segment_chunk_size=7,
            throttle_enabled=False,
        )

        assert result.archive_path.exists()
        assert result.total_projects == 1
        assert result.total_chapters == 2
        assert result.total_segments == 57  # 45 + 12 (no rows skipped or duplicated on tie)
        # Ch 1 (45 segs -> 3 windows) + Ch 2 (12 segs -> 1 window) = 4 fine-tuning samples
        assert result.fine_tuning_samples == 4
        assert len(progress_events) >= 2
        # Only the final ZIP should remain in json_out_dir (no leaked temp dirs)
        assert [p.name for p in json_out_dir.iterdir()] == [result.archive_name]

        with zipfile.ZipFile(result.archive_path, "r") as zf:
            manifest = json.loads(zf.read("dataset_manifest.json").decode("utf-8"))
            assert manifest["total_segments"] == 57
            assert manifest["fine_tuning_samples_count"] == 4

            ch1_data = json.loads(
                zf.read("Chunked_Stream_Saga/chapters/ch_001_Chapter_1.json").decode("utf-8")
            )
            assert len(ch1_data["segments"]) == 45
            assert ch1_data["chapter"]["total_segments"] == 45

            jsonl_lines = [
                json.loads(line)
                for line in zf.read("fine_tuning_train.jsonl").decode("utf-8").splitlines()
                if line.strip()
            ]
            assert len(jsonl_lines) == 4
            assert jsonl_lines[0]["id"] == "Chunked_Stream_Saga_ch001_w000"
            assert jsonl_lines[2]["id"] == "Chunked_Stream_Saga_ch001_w002"
            assert jsonl_lines[3]["id"] == "Chunked_Stream_Saga_ch002_w000"

        # 2. TXT chunked export
        txt_out_dir = tmp_path / "txt_export"
        txt_res = await TaggedDatasetExporterService.export_tagged_dataset_to_file(
            output_dir=txt_out_dir,
            project_ids=[project_id],
            export_format="txt",
            session_factory=factory,
            chapter_page_size=1,
            segment_chunk_size=7,
            throttle_enabled=False,
        )
        assert txt_res.archive_path.exists()
        assert [p.name for p in txt_out_dir.iterdir()] == [txt_res.archive_name]
        with zipfile.ZipFile(txt_res.archive_path, "r") as zf:
            all_txt = zf.read("all_tagged_dataset.txt").decode("utf-8")
            assert "Ch1 line 0" in all_txt
            assert "Ch1 line 44" in all_txt
            assert "Ch2 line 11" in all_txt

        # 3. Cooperative cancellation cleans up all temp files and leaves no partial ZIP
        cancel_out_dir = tmp_path / "cancel_export"
        calls = 0

        async def _cancel_after_two() -> bool:
            nonlocal calls
            calls += 1
            return calls >= 3

        with pytest.raises(ExportCancelledError):
            await TaggedDatasetExporterService.export_tagged_dataset_to_file(
                output_dir=cancel_out_dir,
                project_ids=[project_id],
                export_format="json",
                session_factory=factory,
                is_cancelled=_cancel_after_two,
                chapter_page_size=1,
                segment_chunk_size=7,
                throttle_enabled=False,
            )
        assert list(cancel_out_dir.iterdir()) == []

        # 4. Disk headroom guard aborts cleanly before filling VPS disk
        disk_out_dir = tmp_path / "disk_guard"
        with pytest.raises(RuntimeError, match="Insufficient free disk space"):
            await TaggedDatasetExporterService.export_tagged_dataset_to_file(
                output_dir=disk_out_dir,
                project_ids=[project_id],
                export_format="json",
                session_factory=factory,
                min_free_disk_bytes=10**18,  # impossibly large requirement
                throttle_enabled=False,
            )
    finally:
        client.delete(f"{settings.API_V1_STR}/projects/{project_id}", headers=headers)
