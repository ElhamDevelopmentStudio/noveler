"""End-to-end tests for non-destructive Novel Extension (append chapters)."""

from app.core.config import settings
from fastapi.testclient import TestClient


def _auth_headers(client: TestClient) -> dict[str, str]:
    resp = client.post(
        f"{settings.API_V1_STR}/auth/login",
        json={
            "email": settings.FIRST_USER_EMAIL,
            "password": settings.FIRST_USER_PASSWORD,
        },
    )
    assert resp.status_code == 200
    token = resp.json()["data"]["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _upload_txt(client: TestClient, headers: dict[str, str], filename: str, content: str) -> str:
    resp = client.post(
        f"{settings.API_V1_STR}/attachments/upload",
        headers=headers,
        files={"file": (filename, content.encode("utf-8"), "text/plain")},
    )
    assert resp.status_code in (200, 201), resp.text
    return resp.json()["data"]["id"]


def test_extend_novel_preserves_existing_chapters_and_appends_only_new(client: TestClient):
    headers = _auth_headers(client)

    initial_book = (
        "Chapter 1: Nightmare Begins\n"
        'Sunny opened his eyes. "Where am I?" he muttered.\n\n'
        "Chapter 2: Forgotten Shore\n"
        '"Stay close," Nephis said quietly.\n'
    )
    att_id = _upload_txt(client, headers, "shadow_slave_part1.txt", initial_book)

    proj_resp = client.post(
        f"{settings.API_V1_STR}/projects",
        headers=headers,
        json={
            "title": "Shadow Slave Extend Test",
            "author": "Guiltythree",
            "manuscript_attachment_id": att_id,
        },
    )
    assert proj_resp.status_code == 201, proj_resp.text
    project_id = proj_resp.json()["data"]["id"]

    parse_resp = client.post(
        f"{settings.API_V1_STR}/projects/{project_id}/parse",
        headers=headers,
        json={},
    )
    assert parse_resp.status_code == 200, parse_resp.text
    initial_chapters = client.get(
        f"{settings.API_V1_STR}/projects/{project_id}/chapters", headers=headers
    ).json()["data"]
    assert len(initial_chapters) == 2
    ch1_id = initial_chapters[0]["id"]
    ch2_id = initial_chapters[1]["id"]

    # Mutate a segment in Ch 1 to simulate already-tagged dialogue that must NOT be touched
    ch1_detail = client.get(
        f"{settings.API_V1_STR}/projects/{project_id}/chapters/{ch1_id}", headers=headers
    ).json()["data"]
    first_seg = ch1_detail["segments"][0]
    patch_seg = client.patch(
        f"{settings.API_V1_STR}/projects/{project_id}/segments/{first_seg['id']}",
        headers=headers,
        json={"speaker": "Sunny", "emotion": "tense"},
    )
    assert patch_seg.status_code == 200, patch_seg.text

    # Case A: Upload a FULL updated novel (Ch 1-4) -> auto deduplication must skip Ch 1 & 2, append Ch 3 & 4
    full_updated_book = (
        "Chapter 1: Nightmare Begins\n"
        'Sunny opened his eyes. "Where am I?" he muttered.\n\n'
        "Chapter 2: Forgotten Shore\n"
        '"Stay close," Nephis said quietly.\n\n'
        "Chapter 3: Crimson Spire\n"
        'He spotted 3 shadows moving. "Hold the line!" Cassie shouted.\n\n'
        "Chapter 4: Beyond the Mist\n"
        "The dark sea receded into silence.\n"
    )
    ext_att_id = _upload_txt(client, headers, "shadow_slave_full_1_to_4.txt", full_updated_book)

    preview_resp = client.post(
        f"{settings.API_V1_STR}/projects/{project_id}/extend/preview",
        headers=headers,
        json={"attachment_id": ext_att_id},
    )
    assert preview_resp.status_code == 200, preview_resp.text
    preview = preview_resp.json()["data"]
    assert preview["existing_chapters_count"] == 2
    assert preview["existing_max_chapter_number"] == 2
    assert preview["to_skip_count"] == 2
    assert preview["to_append_count"] == 2
    assert preview["first_new_chapter_number"] == 3
    assert preview["last_new_chapter_number"] == 4

    extend_resp = client.post(
        f"{settings.API_V1_STR}/projects/{project_id}/extend",
        headers=headers,
        json={"attachment_id": ext_att_id, "auto_format": True},
    )
    assert extend_resp.status_code == 200, extend_resp.text
    ext_data = extend_resp.json()["data"]
    assert ext_data["appended_chapters_count"] == 2
    assert ext_data["skipped_chapters_count"] == 2
    assert ext_data["total_chapters_count"] == 4
    assert len(ext_data["appended_chapter_ids"]) == 2
    assert ext_data["first_new_chapter_number"] == 3
    assert ext_data["last_new_chapter_number"] == 4

    # Verify Ch 1 & Ch 2 IDs and custom speaker tag are 100% untouched
    all_chapters = client.get(
        f"{settings.API_V1_STR}/projects/{project_id}/chapters", headers=headers
    ).json()["data"]
    assert [c["chapter_number"] for c in all_chapters] == [1, 2, 3, 4]
    assert all_chapters[0]["id"] == ch1_id
    assert all_chapters[1]["id"] == ch2_id

    ch1_after = client.get(
        f"{settings.API_V1_STR}/projects/{project_id}/chapters/{ch1_id}", headers=headers
    ).json()["data"]
    assert ch1_after["segments"][0]["speaker"] == "Sunny"
    assert ch1_after["segments"][0]["emotion"] == "tense"

    # Case B: Upload a CONTINUATION-ONLY file starting at Chapter 2883
    continuation_only = (
        "Chapter 2883: Sovereign of Shadows\n"
        "The citadel trembled beneath the obsidian sky.\n\n"
        "Chapter 2884: Echoes of the Spell\n"
        '"We keep moving," Sunny said.\n'
    )
    cont_att_id = _upload_txt(client, headers, "shadow_slave_2883_2884.txt", continuation_only)
    cont_resp = client.post(
        f"{settings.API_V1_STR}/projects/{project_id}/extend",
        headers=headers,
        json={"attachment_id": cont_att_id, "auto_format": True},
    )
    assert cont_resp.status_code == 200, cont_resp.text
    cont_data = cont_resp.json()["data"]
    assert cont_data["appended_chapters_count"] == 2
    assert cont_data["skipped_chapters_count"] == 0
    assert cont_data["first_new_chapter_number"] == 2883
    assert cont_data["last_new_chapter_number"] == 2884
    assert cont_data["total_chapters_count"] == 6

    all_chapters_after = client.get(
        f"{settings.API_V1_STR}/projects/{project_id}/chapters", headers=headers
    ).json()["data"]
    assert [c["chapter_number"] for c in all_chapters_after] == [1, 2, 3, 4, 2883, 2884]

    # Cleanup
    client.delete(f"{settings.API_V1_STR}/projects/{project_id}", headers=headers)
